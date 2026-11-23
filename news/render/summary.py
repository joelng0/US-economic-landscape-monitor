"""Build the weekly summary page from one interpretations file, its snapshot,
the Record and Check A.

THE PAGE LOADS NOTHING REMOTE (CLAUDE.md non-negotiable). Model text, article
titles and urls all reach this page, and a remote image or link in it would
fire when the HUMAN opens it -- the standard way injected content leaves an
agent pipeline. So every stored string is escaped, cited urls are shown as
text and never as links, and `assert_no_remote` runs over the finished page
before it is written. It is an assertion, not a convention.

FLAG, NEVER DROP. Quarantined reads, prompt flags and Check A findings are all
shown beside the desk they belong to; the page never hides a read.

HOW A PAGE IS BUILT (`build_page`)
  1. Lookups from the snapshot: each measure's level, benchmark and change,
     each published estimate, gauge and benchmark ref, keyed by the ref a
     desk cites. A ref found nowhere is shown as such, never dropped.
  2. The Record (read-only): this edition's derived status per desk (`read`,
     `unchanged`, an abstention) and the previous read of each theme, for the
     what-changed table. A file not yet ingested renders without both, and
     says so.
  3. Sections: header and banners -> the picture (synthesis + one row per
     desk) -> what changed -> desk by desk (read, rationale, Check A
     findings, flags, evidence) -> about this edition.
  4. `assert_no_remote` over the whole page.
"""

import html
import re
import sqlite3
from datetime import datetime
from html.parser import HTMLParser

from news.processing.themes import load_themes, theme_ids, theme_spec
from news.record import query
from news.record.ingest import state_names

e = html.escape

# Below this many days between editions, most of the week-on-week movement is
# the model re-reading near-identical inputs, not the economy.
SHORT_GAP_DAYS = 6

_IMPULSE = {"positive": ("↑", "up"), "negative": ("↓", "down"),
            "steady": ("→", "flat"), "cant_tell": ("?", "q")}
_LEVEL_SUFFIX = {"pct": "%", "pct_yoy": "% y/y", "pp": "pp", "bp": "bp",
                 "count_k": "k", "index_sd": " SD", "money_mn": " $mn",
                 "pct_qoq_saar": "% q/q saar", "pp_rstar": "pp vs r*"}
_CHANGE_SUFFIX = {"pct_mom": "% m/m", "pct_quantity": "%", "pct": "%",
                  "pp": "pp", "bp": "bp", "count_k": "k", "pct_yoy": "% y/y"}
_DIFF_FIELDS = ("status", "growth_impulse", "inflation_impulse", "importance",
                "persistence", "measure_breadth")
_ABSTAIN_STATUS = {"too_thin", "conflicting"}

# An ALLOWLIST of tags and attributes, checked on the parsed page. A denylist
# of fetching tags misses the next one; a regex over raw text also fires on
# model text that was correctly escaped.
_ALLOWED_TAGS = {"html", "head", "meta", "title", "style", "body", "main", "h1",
                 "h2", "h3", "div", "p", "span", "b", "a", "table", "tr", "th",
                 "td", "ul", "li", "code", "details", "summary", "br"}
_ALLOWED_ATTRS = {"lang", "charset", "name", "content", "class", "id", "title",
                  "colspan", "href"}
_CSS_FETCH = re.compile(r"url\s*\(|@import|image-set\s*\(", re.I)


class _ResourceAudit(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.problems: list[str] = []
        self._in_style = False

    def handle_starttag(self, tag, attrs):
        if tag not in _ALLOWED_TAGS:
            self.problems.append(f"tag <{tag}>")
        for name, value in attrs:
            if name not in _ALLOWED_ATTRS:
                self.problems.append(f"attribute {name!r} on <{tag}>")
            elif name == "href" and not (value or "").startswith("#"):
                self.problems.append(f"href {value!r}")
            elif tag == "meta" and name == "content" and (value or "") not in {
                    "width=device-width,initial-scale=1"}:
                self.problems.append(f"meta content {value!r}")
        self._in_style = tag == "style"

    handle_startendtag = handle_starttag

    def handle_endtag(self, tag):
        self._in_style = False

    def handle_data(self, data):
        if self._in_style and _CSS_FETCH.search(data):
            self.problems.append("CSS that fetches")


def assert_no_remote(page: str) -> None:
    """Refuse a page that could fetch or link anything when opened. Only
    same-page `href="#..."` anchors are allowed; there is no host allowlist."""
    audit = _ResourceAudit()
    audit.feed(page)
    audit.close()
    if audit.problems:
        raise AssertionError("rendered page would load or link a resource: "
                             + "; ".join(sorted(set(audit.problems))))


# --- small formatters ---------------------------------------------------------

def words(slot) -> str:
    if slot in (None, ""):
        return "—"
    return {"cant_tell": "can’t tell", "too_thin": "too thin to tell"}.get(
        slot, str(slot).replace("_", " "))


def _impulse_cell(value) -> str:
    glyph, cls = _IMPULSE.get(value, ("—", "q"))
    return f'<span class="{cls}" title="{e(words(value))}">{glyph}</span>'


def _importance_pill(value) -> str:
    cls = {"high": "hi", "moderate": "mod"}.get(value, "")
    return f'<span class="pill {cls}">{e(words(value))}</span>'


def _num(v, units: str = "") -> str:
    if not isinstance(v, (int, float)):
        return ""
    s = f"{v:,.0f}" if abs(v) >= 1000 else f"{v:.2f}"
    return s + _LEVEL_SUFFIX.get(units or "", "")


def _title(theme: str) -> str:
    special = {"supply_vs_demand": "Supply vs. demand", "soft_hard_gap": "Soft–hard gap"}
    return special.get(theme, theme.replace("_", " ").capitalize())


def _states(output: dict) -> dict:
    """The primary `state` first, then any extra state."""
    names = sorted(state_names(output), key=lambda n: (n != "state", n))
    return {n: output.get(n) for n in names}


def _days_between(a: str, b: str) -> float | None:
    try:
        fmt = "%Y-%m-%dT%H:%M:%SZ"
        return (datetime.strptime(b, fmt) - datetime.strptime(a, fmt)).total_seconds() / 86400
    except (TypeError, ValueError):
        return None


# --- snapshot lookups -----------------------------------------------------------

def _lookups(snapshot: dict) -> dict:
    """Every ref a desk could have seen, by kind. Gauges are keyed by ticker
    and by the de-careted form desks write (`^VIX` -> `VIX`); a benchmark is
    keyed by its `benchmark_ref` and points at the level it benchmarks."""
    levels = {lv.get("measure"): lv for lv in snapshot.get("levels") or []
              if isinstance(lv, dict)}
    published = {p.get("id"): p for p in snapshot.get("published") or []
                 if isinstance(p, dict)}
    gauges = {}
    for g in snapshot.get("price") or []:
        if isinstance(g, dict) and g.get("ticker"):
            gauges[g["ticker"]] = g
            gauges.setdefault(g["ticker"].lstrip("^"), g)
    benchmarks = {}
    for lv in levels.values():
        ref = (lv.get("position_detail") or {}).get("benchmark_ref")
        if ref:
            benchmarks.setdefault(ref, lv)
    return {"levels": levels, "published": published, "gauges": gauges,
            "benchmarks": benchmarks}


def _evidence_rows(output: dict, computed: dict, lk: dict,
                   theme_set: set) -> list[tuple]:
    """(what, ref, value, position, move, role) per cited ref."""
    levels, published = lk["levels"], lk["published"]
    cited = computed.get("cited_articles") or {}
    rows = []
    for ev in output.get("evidence") or []:
        ref, role = str(ev.get("ref", "")), words(ev.get("role", ""))
        if ref in levels:
            lv = levels[ref]
            pd = lv.get("position_detail") or {}
            if lv.get("position"):
                pos = words(lv.get("state") or lv.get("position"))
                if isinstance(pd.get("benchmark_value"), (int, float)):
                    pos += f" (benchmark {_num(pd['benchmark_value'], lv.get('units'))}"
                    pos += f", {pd['benchmark_source']})" if pd.get("benchmark_source") else ")"
            else:
                pos = "no benchmark"
            move = ""
            if lv.get("direction"):
                move = f"{words(lv['direction'])} {words(lv.get('magnitude')) if lv.get('magnitude') else ''}".strip()
                c = lv.get("change")
                if isinstance(c, (int, float)):
                    cu = _CHANGE_SUFFIX.get(lv.get("change_units") or "", "")
                    move += f" ({c:+.0f}{cu}" if cu == "bp" else f" ({c:+.2f}{cu}"
                    move += f", {lv['change_label']})" if lv.get("change_label") else ")"
            value = _num(lv.get("level"), lv.get("units"))
            if lv.get("as_of"):
                value += f" · {lv['as_of']}"
            rows.append((lv.get("label") or ref, ref, value, pos, move, role))
        elif ref in published:
            p = published[ref]
            units = (p.get("units") or {}).get("latest_value") if isinstance(p.get("units"), dict) else ""
            value = _num(p.get("latest_value"), units or "")
            if p.get("latest_date"):
                value += f" · {p['latest_date']}"
            rows.append((p.get("label") or ref, ref, value,
                         f"published estimate — {p.get('attribution') or p.get('publisher') or ''}",
                         "", role))
        elif ref in cited:
            art = cited[ref] or {}
            rows.append((art.get("title") or "(untitled article)", ref,
                         "", f"article: {art.get('url') or 'url not resolved'}", "", role))
        elif ref in lk["benchmarks"]:
            lv = lk["benchmarks"][ref]
            pd = lv.get("position_detail") or {}
            value = _num(pd.get("benchmark_value"), lv.get("units"))
            if pd.get("benchmark_as_of"):
                value += f" · {pd['benchmark_as_of']}"
            rows.append((pd.get("benchmark_source") or ref, ref, value,
                         f"benchmark for {lv.get('label') or lv.get('measure')}", "", role))
        elif ref in lk["gauges"]:
            g = lk["gauges"][ref]
            value = _num(g.get("latest_value"))
            if g.get("latest_date"):
                value += f" · {g['latest_date']}"
            rows.append((g.get("label") or ref, ref, value, "market gauge", "", role))
        elif ref in theme_set:
            rows.append((f"{_title(ref)} desk’s read", ref, "", "upstream read", "", role))
        else:
            rows.append((ref, ref, "", "not found in this snapshot", "", role))
    return rows


# --- the Record ----------------------------------------------------------------

def _record_view(conn, source_run: str) -> dict | None:
    """This edition's reads (audit view, so quarantined reads are present and
    marked) and each theme's previous read. None when the file is not
    ingested."""
    if conn is None:
        return None
    eds = query.editions(conn)
    idx = next((i for i, ed in enumerate(eds) if ed["source_run"] == source_run), None)
    if idx is None:
        return None
    edition = eds[idx]
    current, prior = {}, {}
    themes_here = {r["theme"] for r in conn.execute(
        "SELECT theme FROM read_events WHERE edition_id = ?", (edition["edition_id"],))}
    for theme in themes_here:
        hist = query.theme_history(conn, theme, include_quarantined=True)
        pos = next((i for i, r in enumerate(hist) if r["edition_id"] == edition["edition_id"]), None)
        if pos is None:
            continue
        current[theme] = hist[pos]
        if pos > 0:
            prior[theme] = hist[pos - 1]
    prev_edition = eds[idx - 1] if idx > 0 else None
    return {"edition": edition, "number": idx + 1, "total": len(eds),
            "current": current, "prior": prior, "prev_edition": prev_edition}


def _diff_rows(conn, rec: dict, units: dict, order: list) -> list[tuple]:
    rows = []
    for theme in order:
        cur, pr = rec["current"].get(theme), rec["prior"].get(theme)
        if cur is None or pr is None:
            continue
        before = query.states_for(conn, pr["event_id"])
        after = query.states_for(conn, cur["event_id"])
        diffs = [(k, before.get(k), after.get(k))
                 for k in sorted(set(before) | set(after)) if before.get(k) != after.get(k)]
        for f in _DIFF_FIELDS:
            col = "model_status" if f == "status" else f
            if pr[col] != cur[col]:
                diffs.append((f, pr[col], cur[col]))
        for i, (field, b, a) in enumerate(diffs):
            rows.append((theme if i == 0 else "", field, b, a))
    return rows


# --- page ----------------------------------------------------------------------

CSS = """
:root{--bg:#fbfaf7;--fg:#1d1d1b;--mut:#6b6a66;--line:#e4e1da;--card:#fff;
--up:#1f7a4d;--down:#b3412f;--q:#8a8780;--acc:#2c5d8f;--warn:#9a6a00;--warnbg:#fff6df;
--bad:#b3412f;--badbg:#fdecea}
@media (prefers-color-scheme:dark){:root{--bg:#161615;--fg:#ebe9e4;--mut:#a09e98;
--line:#33322f;--card:#1f1f1d;--up:#5cc293;--down:#ef8a78;--q:#8d8a83;--acc:#86b3e0;
--warn:#e3b54f;--warnbg:#2c2615;--bad:#ef8a78;--badbg:#341c18}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);
font:15px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:1000px;margin:0 auto;padding:28px 16px 64px}
h1{font-size:26px;margin:0 0 4px}h2{font-size:18px;margin:36px 0 10px;
padding-bottom:6px;border-bottom:1px solid var(--line)}h3{font-size:16px;margin:0 0 4px}
a{color:var(--acc)}.mut{color:var(--mut)}.small{font-size:13px}
.banner{background:var(--warnbg);border:1px solid var(--warn);padding:10px 14px;
border-radius:8px;margin:12px 0;font-size:14px}
.banner.bad{background:var(--badbg);border-color:var(--bad)}
table{width:100%;border-collapse:collapse;font-size:14px}
th,td{text-align:left;padding:7px 8px;border-bottom:1px solid var(--line);vertical-align:top}
th{font-weight:600;color:var(--mut);font-size:12px;text-transform:uppercase;letter-spacing:.04em}
.wrap{overflow-x:auto}
.up{color:var(--up);font-weight:700}.down{color:var(--down);font-weight:700}
.flat{font-weight:700}.q{color:var(--q)}
.pill{display:inline-block;padding:1px 8px;border-radius:99px;border:1px solid var(--line);
font-size:12px;white-space:nowrap}
.hi{border-color:var(--down);color:var(--down)}.mod{border-color:var(--warn);color:var(--warn)}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px;margin:14px 0}
.card.quar{border:2px solid var(--bad)}
.syn{background:var(--card);border-left:4px solid var(--acc);padding:12px 16px;border-radius:6px}
.find{font-size:13px;margin:4px 0;padding:4px 8px;border-radius:6px}
.find.hard{background:var(--badbg);border-left:3px solid var(--bad)}
.find.review{background:var(--warnbg);border-left:3px solid var(--warn)}
details summary{cursor:pointer;color:var(--acc);font-size:14px;margin-top:8px}
code{font-size:12.5px;background:var(--line);padding:0 4px;border-radius:4px;word-break:break-all}
"""


def build_page(interp: dict, snapshot: dict, conn: sqlite3.Connection | None,
               check_report: dict | None, *, check_error: str | None = None,
               themes_cfg: dict | None = None) -> str:
    themes_cfg = themes_cfg or load_themes()
    units = interp.get("interpretations") or {}
    base, derived = theme_ids(themes_cfg, "base"), theme_ids(themes_cfg, "derived")
    synth = theme_ids(themes_cfg, "synthesis")
    order = [t for t in base + derived + synth if t in units]
    order += [t for t in units if t not in order]
    desks = [t for t in order if t not in synth]
    theme_set = set(theme_ids(themes_cfg))
    lk = _lookups(snapshot)
    rec = _record_view(conn, interp.get("source_run", ""))
    findings = {name: r.get("findings") or []
                for name, r in ((check_report or {}).get("buckets") or {}).items()}

    def output_of(t):
        return (units.get(t) or {}).get("output") or {}

    def status_of(t):
        row = rec["current"].get(t) if rec else None
        return row["record_status"] if row is not None else output_of(t).get("status")

    out = [
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>Economic Landscape Summary</title><style>{CSS}</style></head><body><main>"
    ]

    # --- header -----------------------------------------------------------------
    as_of = interp.get("as_of") or ""
    dates = sorted(c for c in ((units[t].get("computed") or {}).get("data_as_of") for t in units) if c)
    out.append("<h1>The economic landscape — weekly read</h1>")
    head = [f"Run {e(as_of[:10])}"]
    if rec:
        head.insert(0, f"Edition {rec['number']} of {rec['total']}")
    if dates:
        head.append(f"evidence dated {e(dates[0])} to {e(dates[-1])}")
    out.append(f"<div class='mut'>{' · '.join(head)}</div>")

    # --- banners: the reader must see these before any number --------------------
    if rec is None:
        out.append("<div class='banner'><b>Not in the Record yet.</b> Statuses come from the "
                   "file, not the Record, and there is no comparison with last week. Run "
                   "<code>python -m news.record ingest</code> and render again.</div>")
    elif rec["prev_edition"] is not None:
        gap = _days_between(rec["prev_edition"]["as_of"], rec["edition"]["as_of"])
        if gap is not None and gap < SHORT_GAP_DAYS:
            out.append(f"<div class='banner'><b>Only {gap:.0f} days since the previous "
                       "edition.</b> Little new data arrived in that time, so most of what "
                       "changed below is the model re-reading near-identical inputs, not the "
                       "economy.</div>")
    errored = [t for t in order if (units.get(t) or {}).get("error") or not output_of(t)]
    if errored:
        out.append("<div class='banner bad'><b>Desks with no read this edition:</b> "
                   f"{e(', '.join(_title(t) for t in errored))}.</div>")
    if check_report is not None:
        s = check_report.get("summary") or {}
        n_hard = s.get("total_hard_fails", 0)
        n_review = sum(1 for fs in findings.values() for f in fs if f.get("severity") != "hard")
        cls = "banner bad" if n_hard else "banner"
        out.append(f"<div class='{cls}'><b>Automated check:</b> {n_hard} hard failure(s), "
                   f"{n_review} item(s) for review. Each is shown under its desk below. "
                   "A hard failure is a definite defect, such as a citation that does not "
                   "exist; a review item is a heuristic that is often a false alarm.</div>")
    else:
        out.append("<div class='banner bad'><b>Automated check did not run:</b> "
                   f"{e(check_error or 'no report supplied')}</div>")
    quarantined = [t for t in order if rec and rec["current"].get(t) is not None
                   and rec["current"][t]["quarantined"]]
    if quarantined:
        out.append("<div class='banner bad'><b>Quarantined:</b> "
                   f"{e(', '.join(_title(t) for t in quarantined))} read text the pipeline "
                   "flagged as possible prompt injection. Shown below, marked, and excluded "
                   "from the Record’s default view until a person clears it.</div>")

    # --- the picture -------------------------------------------------------------
    out.append("<h2>The picture</h2>")
    for t in synth:
        if output_of(t):
            out.append(f"<div class='syn'>{e(output_of(t).get('read', ''))}</div>")
            st = _states(output_of(t))
            out.append(f"<p class='small mut'>Overall: <b>{e(', '.join(words(v) for v in st.values()))}</b>. "
                       "Restated by the synthesis desk from the other desks’ reads; it adds "
                       "no claim of its own.</p>")
    out.append("<div class='wrap'><table><tr><th>Desk</th><th>Where it sits</th><th>Status</th>"
               "<th title='growth impulse'>Growth</th><th title='inflation impulse'>Inflation</th>"
               "<th>Breadth</th><th>Persistence</th><th>Importance</th></tr>")
    for t in desks:
        o = output_of(t)
        if not o:
            out.append(f"<tr><td><a href='#{e(t)}'>{e(_title(t))}</a></td>"
                       "<td colspan='7' class='mut'>no read</td></tr>")
            continue
        st = _states(o)
        st_txt = "<br>".join(
            e(words(v)) + (f" <span class='mut small'>({e(words(k))})</span>" if k != "state" else "")
            for k, v in st.items())
        row = rec["current"].get(t) if rec else None
        marks = []
        if row is not None and row["provisional"]:
            marks.append("<span class='pill' title='rests on a stale or revision-prone print'>provisional</span>")
        if row is not None and row["quarantined"]:
            marks.append("<span class='pill hi'>quarantined</span>")
        n_hard = sum(1 for f in findings.get(t, []) if f.get("severity") == "hard")
        if n_hard:
            marks.append(f"<span class='pill hi'>{n_hard} check fail</span>")
        tier = " <span class='mut small'>derived</span>" if t in derived else ""
        out.append(
            f"<tr><td><a href='#{e(t)}'><b>{e(_title(t))}</b></a>{tier}</td><td>{st_txt}</td>"
            f"<td>{e(words(status_of(t)))} {' '.join(marks)}</td>"
            f"<td>{_impulse_cell(o.get('growth_impulse'))}</td>"
            f"<td>{_impulse_cell(o.get('inflation_impulse'))}</td>"
            f"<td>{e(words(o.get('measure_breadth')))}</td><td>{e(words(o.get('persistence')))}</td>"
            f"<td>{_importance_pill(o.get('importance'))}</td></tr>")
    out.append("</table></div>")
    out.append("<p class='small mut'>↑ ↓ → are the direction the desk’s evidence moved over "
               "the horizon its cited figures name; ? means the desk declined to say. “Where it "
               "sits” is a level, never a direction. <b>Unchanged</b> means the Record found "
               "the same call as last week. <b>Provisional</b> means the read rests on a stale "
               "or revision-prone figure.</p>")

    # --- what changed -------------------------------------------------------------
    out.append("<h2>What changed since the last edition</h2>")
    if rec is None or rec["prev_edition"] is None:
        out.append("<p class='mut'>No earlier edition to compare with.</p>")
    else:
        rows = _diff_rows(conn, rec, units, order)
        prev = rec["prev_edition"]["as_of"][:10]
        if not rows:
            out.append(f"<p>Nothing material changed since {e(prev)}.</p>")
        else:
            out.append(f"<div class='wrap'><table><tr><th>Desk</th><th>Field</th>"
                       f"<th>Was ({e(prev)})</th><th>Now</th></tr>")
            for theme, field, b, a in rows:
                out.append(f"<tr><td>{'<b>' + e(_title(theme)) + '</b>' if theme else ''}</td>"
                           f"<td>{e(words(field))}</td><td class='mut'>{e(words(b))}</td>"
                           f"<td>{e(words(a))}</td></tr>")
            out.append("</table></div>")

    # --- desk by desk -------------------------------------------------------------
    out.append("<h2>Desk by desk</h2>")
    for t in order:
        unit = units.get(t) or {}
        o, computed = output_of(t), unit.get("computed") or {}
        spec = theme_spec(t, themes_cfg) or {}
        row = rec["current"].get(t) if rec else None
        quar = row is not None and row["quarantined"]
        out.append(f"<div class='card{' quar' if quar else ''}' id='{e(t)}'>")
        if not o:
            out.append(f"<h3>{e(_title(t))}</h3><p class='mut'>No read: "
                       f"{e(unit.get('error') or 'no output')}</p></div>")
            continue
        st = _states(o)
        out.append(f"<h3>{e(_title(t))} <span class='mut small'>— "
                   f"{e(', '.join(words(v) for v in st.values()))}</span> "
                   f"{_importance_pill(o.get('importance'))}</h3>")
        if spec.get("question"):
            out.append(f"<div class='small mut'>{e(spec['question'])}</div>")
        if quar:
            out.append("<div class='banner bad'>Quarantined: this desk read text flagged as "
                       "possible prompt injection.</div>")
        out.append(f"<p>{e(o.get('read', ''))}</p>")
        out.append(f"<p class='small'><b>Why this importance:</b> {e(o.get('importance_rationale', ''))}</p>")
        for f in findings.get(t, []):
            sev = "hard" if f.get("severity") == "hard" else "review"
            label = "Check failed" if sev == "hard" else "Review"
            out.append(f"<div class='find {sev}'><b>{label}</b> <code>{e(f.get('code', ''))}</code> "
                       f"{e(f.get('message', ''))}</div>")
        # Pipeline flags fire on most desks every week, so they are counted in
        # the footer; flags on the PROMPT discriminate, so they stay here.
        flags = list(unit.get("prompt_flags") or [])
        flags += [f for f in computed.get("pipeline_flags") or [] if "flag" in str(f)]
        model_flags = list(o.get("flags") or [])
        if flags or model_flags:
            parts = []
            if flags:
                parts.append("prompt: " + ", ".join(e(str(x)) for x in flags))
            if model_flags:
                parts.append("desk: " + ", ".join(e(str(x)) for x in model_flags))
            out.append(f"<div class='small mut'>Flags — {' · '.join(parts)}</div>")
        rows = _evidence_rows(o, computed, lk, theme_set)
        dated = f" · data as of {e(computed['data_as_of'])}" if computed.get("data_as_of") else ""
        out.append(f"<details><summary>Evidence cited ({len(rows)}){dated}</summary>"
                   "<div class='wrap'><table><tr><th>What</th><th>Value</th><th>Position</th>"
                   "<th>Move</th><th>Cited as</th></tr>")
        for what, ref, value, pos, move, role in rows:
            out.append(f"<tr><td>{e(what)} <code>{e(ref)}</code></td><td>{e(value)}</td>"
                       f"<td>{e(pos)}</td><td>{e(move)}</td><td class='mut'>{e(role)}</td></tr>")
        out.append("</table></div></details></div>")

    # --- about --------------------------------------------------------------------
    usage = interp.get("usage_total") or {}
    served = sorted({m for u in units.values() for p in (u.get("usage") or {}).values()
                     if isinstance(p, dict) for m in (p.get("served_models") or [])})
    out.append("<h2>About this edition</h2><ul class='small'>")
    out.append(f"<li>Files: <code>{e(interp.get('source_run', ''))}</code> and its interpretations.</li>")
    if isinstance(usage.get("total_tokens"), int):
        out.append(f"<li>Model usage: {usage['total_tokens']:,} tokens.</li>")
    if served:
        out.append(f"<li>Models served: {e(', '.join(served))}.</li>")
    flag_count: dict = {}
    for u in units.values():
        for f in (u.get("computed") or {}).get("pipeline_flags") or []:
            flag_count[f] = flag_count.get(f, 0) + 1
    if flag_count:
        out.append("<li>Pipeline flags: " + ", ".join(
            f"<code>{e(str(k))}</code> on {n} of {len(units)} desks"
            for k, n in sorted(flag_count.items())) + ".</li>")
    if check_report is not None:
        by_code = (check_report.get("summary") or {}).get("findings_by_code") or {}
        if by_code:
            out.append("<li>Check findings by kind: " + ", ".join(
                f"<code>{e(k)}</code> ×{n}" for k, n in sorted(by_code.items())) + ".</li>")
    out.append("<li>Published model estimates are attributed to their publisher and never "
               "re-fitted. A published forecast is reported as a fact about that model.</li>")
    out.append("<li>This page loads nothing from the internet. Article addresses are shown "
               "as text, not links.</li></ul>")
    out.append("</main></body></html>")

    page = "\n".join(out)
    assert_no_remote(page)
    return page
