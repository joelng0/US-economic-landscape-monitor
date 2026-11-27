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

EVERY PLAIN SENTENCE IS A DESK'S OWN. The page writes no claim of its own: the
readable text is each desk's recorded `plain_summary`, and the page adds only
fixed labels around it.

HOW A PAGE IS BUILT (`build_page`)
  1. Lookups from the snapshot: each measure's level, benchmark and change,
     each published estimate, gauge and benchmark ref, keyed by the ref a
     desk cites, plus each series' frequency and next release. A ref found
     nowhere is shown as such, never dropped.
  2. The Record (read-only): this edition's derived status per desk, the
     previous read of each theme, and how long each call has held. A file not
     yet ingested renders without them, and says so.
  3. Three layers, each usable alone:
       THIS WEEK  -- the synthesis desk's three-sentence summary, then one
                     bullet per base desk: topic, state, and the desk's own
                     one-line `plain_summary`.
       WHY        -- what changed (split by the measured noise floor), how
                     the pieces fit (derived desks + the full synthesis read),
                     how long each call has held, desk detail collapsed.
       CHECK THIS -- Check A in plain words, data freshness (period covered,
                     published, next release), provenance.
     Terms carry a hover definition (the `title` attribute, so nothing is
     fetched) and link to a glossary at the foot, both read from
     `news/config/glossary.yaml`.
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
from news.render.glossary import load_glossary

e = html.escape

# Below this many days between editions, most of the week-on-week movement is
# the model re-reading near-identical inputs, not the economy.
SHORT_GAP_DAYS = 6

_LEVEL_SUFFIX = {"pct": "%", "pct_yoy": "% y/y", "pp": "pp", "bp": "bp",
                 "count_k": "k", "index_sd": " SD", "money_mn": " $mn",
                 "pct_qoq_saar": "% q/q saar", "pp_rstar": "pp vs r*"}
_CHANGE_SUFFIX = {"pct_mom": "% m/m", "pct_quantity": "%", "pct": "%",
                  "pp": "pp", "bp": "bp", "count_k": "k", "pct_yoy": "% y/y"}
_DIFF_FIELDS = ("status", "growth_impulse", "inflation_impulse", "importance",
                "persistence", "measure_breadth")
_ABSTAIN_STATUS = {"too_thin", "conflicting"}

_DIRECTION_WORDS = {"positive": "picking up", "negative": "slowing",
                    "steady": "holding steady", "cant_tell": "no clear direction"}
# Short topic names for the layer-1 bullets -- labels only, never a claim.
_TOPIC = {"growth": "Growth", "labour": "Jobs", "inflation": "Inflation",
          "expectations": "Inflation expectations",
          "policy_stance": "Interest-rate policy",
          "financial_conditions": "Borrowing conditions",
          "trade_restriction": "Trade restrictions",
          "fiscal_stance": "Government spending"}
NOT_ASKED = "not this desk’s question"
_STATUS_WORDS = {"unchanged": "same call as last edition",
                 "too_thin": "not enough evidence", "conflicting": "evidence conflicts"}

# Fields whose repeat agreement on IDENTICAL input was only ~70% (Check B,
# DEVLOG 2026-11-17); a change in one of them is weak evidence of anything.
NOISY_FIELDS = {"persistence", "measure_breadth", "rstar_sensitivity"}

# Check A codes in plain words. The technical message stays one click away.
_CHECK_WORDS = {
    "hallucinated_citation": "cited a source that does not exist in this week's data",
    "unresolved_ref": "cited something that could not be matched (a tool may have supplied it)",
    "malformed_ref": "cited a real source but wrote its name in a non-standard way",
    "upstream_role_misuse": "cited another desk's read in the wrong way",
    "schema_invalid": "produced output that does not fit the required format",
    "theme_mismatch": "labelled its output with the wrong desk",
    "forecast_language": "used forecasting language; desks report, they do not predict",
    "verification_overclaim": "used words like 'confirms' about thinly sourced news",
    "unsupported_importance": "rated importance high without stating grounds for it",
    "off_axis_impulse": "called a direction without citing a measure of that kind",
    "news_only_read": "rested its read on news alone, with figures available",
    "uncited_number": "wrote a number that could not be traced to the data it was shown",
    "post_cutoff_reference": "mentioned a date later than this week's data",
    "flagged_content": "relied on text flagged as a possible prompt injection",
    "flagged_prompt_content": "was shown text flagged as a possible prompt injection",
}
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct",
           "Nov", "Dec")

# An ALLOWLIST of tags and attributes, checked on the parsed page. A denylist
# of fetching tags misses the next one; a regex over raw text also fires on
# model text that was correctly escaped.
_ALLOWED_TAGS = {"html", "head", "meta", "title", "style", "body", "main", "h1",
                 "h2", "h3", "div", "p", "span", "b", "a", "table", "tr", "th",
                 "td", "ul", "li", "code", "details", "summary", "br",
                 "dl", "dt", "dd"}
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


def _importance_pill(value) -> str:
    cls = {"high": "hi", "moderate": "mod"}.get(value, "")
    return f'<span class="pill {cls}">{e(words(value))} importance</span>'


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


def period_label(date: str | None, freq: str | None) -> str:
    """The PERIOD a dated observation covers. FRED dates a period by its first
    day, so '2026-07-01' on a quarterly series is Q3 -- which a raw date hides."""
    try:
        y, m, d = int(date[:4]), int(date[5:7]), int(date[8:10])
    except (TypeError, ValueError):
        return date or "—"
    if freq == "quarterly":
        return f"Q{(m - 1) // 3 + 1} {y}"
    if freq == "monthly":
        return f"{_MONTHS[m - 1]} {y}"
    if freq == "weekly":
        return f"week of {d} {_MONTHS[m - 1]} {y}"
    return f"{d} {_MONTHS[m - 1]} {y}"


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
    series = {}
    for group in (snapshot.get("data") or {}).values():
        for x in group if isinstance(group, list) else []:
            if isinstance(x, dict) and x.get("id"):
                series[x["id"]] = x
    calendar = {sid: r.get("next_date") for r in snapshot.get("release_calendar") or []
                if isinstance(r, dict) for sid in r.get("series_ids") or []}
    return {"levels": levels, "published": published, "gauges": gauges,
            "benchmarks": benchmarks, "series": series, "calendar": calendar}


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
            freq = (lk["series"].get(ref) or {}).get("freq")
            if lv.get("as_of"):
                value += f" · {period_label(lv['as_of'], freq)}"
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


def _freshness_rows(units: dict, lk: dict) -> list[tuple]:
    """(label, ref, period, published, next release, cited by) per cited
    measure or published estimate, oldest period first."""
    cited: dict = {}
    for t, u in units.items():
        for ev in ((u or {}).get("output") or {}).get("evidence") or []:
            desks = cited.setdefault(str(ev.get("ref", "")), [])
            if t not in desks:
                desks.append(t)
    rows = []
    for ref, desks in cited.items():
        if ref in lk["levels"]:
            lv, sr = lk["levels"][ref], lk["series"].get(ref) or {}
            date = lv.get("as_of")
            rows.append((date or "", lv.get("label") or ref, ref,
                         period_label(date, sr.get("freq")),
                         (sr.get("last_updated") or "")[:10] or "—",
                         lk["calendar"].get(ref) or "not on FRED's calendar", desks))
        elif ref in lk["published"]:
            pe = lk["published"][ref]
            date = pe.get("latest_date")
            cadence = pe.get("cadence") or ""
            rows.append((date or "", pe.get("label") or ref, ref,
                         period_label(date, cadence.split(" ")[0]) if date
                         else "no date stored", "—", cadence or "—", desks))
    rows.sort(key=lambda r: r[0])
    return [r[1:] for r in rows]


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


def diff_rows(conn, rec: dict, order: list) -> list[tuple]:
    """(theme, field, was, now) for every field that moved, the theme named
    on every row."""
    rows = []
    for theme in order:
        cur, pr = rec["current"].get(theme), rec["prior"].get(theme)
        if cur is None or pr is None:
            continue
        before = query.states_for(conn, pr["event_id"])
        after = query.states_for(conn, cur["event_id"])
        for k in sorted(set(before) | set(after)):
            if before.get(k) != after.get(k):
                rows.append((theme, k, before.get(k), after.get(k)))
        for f in _DIFF_FIELDS:
            col = "model_status" if f == "status" else f
            if pr[col] != cur[col]:
                rows.append((theme, f, pr[col], cur[col]))
    return rows


def streak(conn, theme: str, edition_id: int) -> int:
    """Consecutive editions, ending at this one, carrying the same state(s)."""
    hist = query.theme_history(conn, theme, include_quarantined=True)
    pos = next((i for i, r in enumerate(hist) if r["edition_id"] == edition_id), None)
    if pos is None:
        return 0
    here, n = query.states_for(conn, hist[pos]["event_id"]), 1
    for r in reversed(hist[:pos]):
        if query.states_for(conn, r["event_id"]) != here:
            break
        n += 1
    return n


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
main{max-width:1180px;margin:0 auto;padding:28px 16px 64px}
h1{font-size:26px;margin:0 0 4px}h2{font-size:18px;margin:30px 0 10px;
padding-bottom:6px;border-bottom:1px solid var(--line)}h3{font-size:16px;margin:0 0 4px}
a{color:var(--acc)}.mut{color:var(--mut)}.small{font-size:13px}
.layer{font-size:13px;letter-spacing:.08em;text-transform:uppercase;color:var(--acc);
margin:48px 0 0;font-weight:700}
.banner{background:var(--warnbg);border:1px solid var(--warn);padding:10px 14px;
border-radius:8px;margin:12px 0;font-size:14px}
.banner.bad{background:var(--badbg);border-color:var(--bad)}
.headline{background:var(--card);border-left:4px solid var(--acc);padding:14px 20px;
border-radius:6px;font-size:17px;margin:12px 0 6px}
ul.points{list-style:none;padding:0;margin:14px 0}
ul.points li{padding:7px 0;border-bottom:1px solid var(--line)}
ul.points li.abst{color:var(--mut)}
ul.points .topic{display:inline-block;min-width:190px;font-weight:700}
.syn{background:var(--card);border-left:4px solid var(--acc);padding:12px 16px;border-radius:6px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px}
.card{margin:12px 0}
table{width:100%;border-collapse:collapse;font-size:14px}
th,td{text-align:left;padding:7px 8px;border-bottom:1px solid var(--line);vertical-align:top}
th{font-weight:600;color:var(--mut);font-size:12px;text-transform:uppercase;letter-spacing:.04em}
.wrap{overflow-x:auto}
.pill{display:inline-block;padding:1px 8px;border-radius:99px;border:1px solid var(--line);
font-size:12px;white-space:nowrap}
.hi{border-color:var(--down);color:var(--down)}.mod{border-color:var(--warn);color:var(--warn)}
.find{font-size:14px;margin:6px 0;padding:6px 10px;border-radius:6px}
.find.hard{background:var(--badbg);border-left:3px solid var(--bad)}
.find.review{background:var(--warnbg);border-left:3px solid var(--warn)}
details summary{cursor:pointer;color:var(--acc);font-size:13px;margin-top:6px}
details.desk{background:var(--card);border:1px solid var(--line);border-radius:10px;
padding:10px 16px;margin:10px 0}
details.desk.quar{border:2px solid var(--bad)}
details.desk>summary{font-size:15px;color:var(--fg);margin:0}
.term{border-bottom:1px dotted var(--mut);cursor:help}
.gloss dt{font-weight:700;margin-top:10px}.gloss dd{margin:2px 0 0 0;font-size:14px}
code{font-size:12.5px;background:var(--line);padding:0 4px;border-radius:4px;word-break:break-all}
"""


def build_page(interp: dict, snapshot: dict, conn: sqlite3.Connection | None,
               check_report: dict | None, *, check_error: str | None = None,
               themes_cfg: dict | None = None, glossary: dict | None = None) -> str:
    themes_cfg = themes_cfg or load_themes()
    glossary = load_glossary() if glossary is None else glossary
    g_measures = glossary.get("measures") or {}
    g_states = glossary.get("states") or {}
    g_concepts = glossary.get("concepts") or {}
    cited_refs: list = []
    units = interp.get("interpretations") or {}
    base, derived = theme_ids(themes_cfg, "base"), theme_ids(themes_cfg, "derived")
    synth = theme_ids(themes_cfg, "synthesis")
    order = [t for t in base + derived + synth if t in units]
    order += [t for t in units if t not in order]
    theme_set = set(theme_ids(themes_cfg))
    lk = _lookups(snapshot)
    rec = _record_view(conn, interp.get("source_run", ""))
    findings = {name: r.get("findings") or []
                for name, r in ((check_report or {}).get("buckets") or {}).items()}

    def output_of(t):
        return (units.get(t) or {}).get("output") or {}

    def row_of(t):
        return rec["current"].get(t) if rec else None

    def status_of(t):
        row = row_of(t)
        return row["record_status"] if row is not None else output_of(t).get("status")

    def term(text, definition):
        """Visible text with a hover definition; plain text when none exists."""
        if not definition:
            return e(text)
        return f"<span class='term' title='{e(definition)}'>{e(text)}</span>"

    def measure_cell(label, ref):
        entry = g_measures.get(ref)
        if not entry:
            return f"{e(label)} <code>{e(ref)}</code>"
        if ref not in cited_refs:
            cited_refs.append(ref)
        tip = " ".join(x for x in (entry.get("what"), entry.get("how_to_read")) if x)
        return f"{term(label, tip)} <a href='#g-{e(ref)}'><code>{e(ref)}</code></a>"

    def state_html(t, o):
        parts = []
        for k, v in _states(o).items():
            tip = (g_states.get(t) or {}).get(v) or (
                g_concepts.get("cant_tell") if v == "cant_tell" else "")
            parts.append(term(words(v), tip)
                         + (f" ({e(words(k))})" if k != "state" else ""))
        return " · ".join(parts)

    def direction_html(t, field):
        text = direction(t, field)
        if text == NOT_ASKED:
            return term(text, g_concepts.get("not_asked"))
        if output_of(t).get(field) == "cant_tell":
            return term(text, g_concepts.get("cant_tell"))
        return term(text, g_concepts.get("direction"))

    def concept(text, key):
        return term(text, g_concepts.get(key))

    def not_asked(t):
        return ((theme_spec(t, themes_cfg) or {}).get("impulses") == "not_asked")

    def direction(t, field):
        value = output_of(t).get(field)
        if value == "cant_tell" and not_asked(t):
            return NOT_ASKED
        return _DIRECTION_WORDS.get(value, "—")

    def state_text(o):
        return " · ".join(words(v) + (f" ({words(k)})" if k != "state" else "")
                          for k, v in _states(o).items())

    def marks_of(t):
        row, marks = row_of(t), []
        if row is not None and row["provisional"]:
            marks.append("<span class='pill' title='rests on a stale or revision-prone "
                         "figure'>provisional</span>")
        if row is not None and row["quarantined"]:
            marks.append("<span class='pill hi'>quarantined</span>")
        n_hard = sum(1 for f in findings.get(t, []) if f.get("severity") == "hard")
        if n_hard:
            marks.append(f"<span class='pill hi'>{n_hard} check failure</span>")
        return " ".join(marks)

    def plain_of(o):
        if o.get("plain_summary"):
            return e(o["plain_summary"])
        return "<span class='mut'>No plain-language summary in this run.</span>"

    out = [
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>Economic Landscape Summary</title><style>{CSS}</style></head><body><main>"
    ]

    # --- header and banners -------------------------------------------------------
    as_of = interp.get("as_of") or ""
    out.append("<h1>The economic landscape — weekly read</h1>")
    head = [f"Run {e(as_of[:10])}"]
    if rec:
        head.insert(0, f"Edition {rec['number']} of {rec['total']}")
    out.append(f"<div class='mut'>{' · '.join(head)}</div>")

    if rec is None:
        out.append("<div class='banner'><b>Not in the Record yet.</b> Statuses come from the "
                   "file, and there is no comparison with last week. Run "
                   "<code>python -m news.record ingest</code> and render again.</div>")
    errored = [t for t in order if (units.get(t) or {}).get("error") or not output_of(t)]
    if errored:
        out.append("<div class='banner bad'><b>Desks with no read this edition:</b> "
                   f"{e(', '.join(_title(t) for t in errored))}.</div>")
    quarantined = [t for t in order if row_of(t) is not None and row_of(t)["quarantined"]]
    if quarantined:
        out.append("<div class='banner bad'><b>Quarantined:</b> "
                   f"{e(', '.join(_title(t) for t in quarantined))} read text flagged as "
                   "possible prompt injection. Shown and marked; excluded from the Record’s "
                   "default view until a person clears it.</div>")
    if check_report is None:
        out.append("<div class='banner bad'><b>Automated check did not run:</b> "
                   f"{e(check_error or 'no report supplied')}</div>")
    else:
        n_hard = (check_report.get("summary") or {}).get("total_hard_fails", 0)
        if n_hard:
            out.append(f"<div class='banner bad'><b>{n_hard} definite problem(s) found by the "
                       "automated check.</b> See <a href='#check'>Check this</a>.</div>")

    # --- LAYER 1: THIS WEEK ----------------------------------------------------------
    out.append("<div class='layer'>1 · This week</div>")
    for t in synth:
        o = output_of(t)
        if o:
            text = plain_of(o) if o.get("plain_summary") else e(o.get("read", ""))
            out.append(f"<div class='headline'>{text}</div>")
            out.append("<p class='small mut'>Written by the synthesis desk. Overall picture: "
                       f"<b>{e(state_text(o))}</b>.</p>")
    out.append("<ul class='points'>")
    for t in [d for d in base if d in units]:
        o = output_of(t)
        topic = _TOPIC.get(t, _title(t))
        if not o:
            out.append(f"<li class='abst'><span class='topic'>{e(topic)}</span> no read</li>")
            continue
        status = _STATUS_WORDS.get(status_of(t), "")
        status_html = f" <span class='mut small'>({e(status)})</span>" if status else ""
        cls = " class='abst'" if o.get("status") in _ABSTAIN_STATUS else ""
        out.append(f"<li{cls}><span class='topic'><a href='#{e(t)}'>{e(topic)}</a></span>"
                   f"<b>{state_html(t, o)}</b>{status_html} — {plain_of(o)} {marks_of(t)}</li>")
    out.append("</ul>")

    # --- LAYER 2: WHY ----------------------------------------------------------------
    out.append("<div class='layer'>2 · Why</div>")
    out.append("<h2>What changed since the last edition</h2>")
    if rec is None or rec["prev_edition"] is None:
        out.append("<p class='mut'>No earlier edition to compare with.</p>")
    else:
        gap = _days_between(rec["prev_edition"]["as_of"], rec["edition"]["as_of"])
        if gap is not None and gap < SHORT_GAP_DAYS:
            out.append(f"<div class='banner'><b>Only {gap:.0f} days since the previous "
                       "edition.</b> Little new data arrived, so most changes below are the "
                       "model re-reading near-identical inputs, not the economy.</div>")
        rows = diff_rows(conn, rec, order)
        prev = rec["prev_edition"]["as_of"][:10]
        if not rows:
            out.append(f"<p>Nothing changed since {e(prev)}.</p>")
        for noisy, title, note in (
                (False, "Changes worth noticing", ""),
                (True, "Probably noise",
                 "These fields often change even when the data has not.")):
            group = [r for r in rows if (r[1] in NOISY_FIELDS) == noisy]
            if not group:
                continue
            out.append(f"<h3>{title}</h3>"
                       + (f"<p class='small mut'>{note}</p>" if note else ""))
            out.append("<div class='wrap'><table><tr><th>Desk</th><th>What</th>"
                       f"<th>Was ({e(prev)})</th><th>Now</th></tr>")
            last = None
            for theme, field, was, now in group:
                label = f"<b>{e(_title(theme))}</b>" if theme != last else ""
                last = theme
                was_w, now_w = words(was), words(now)
                if field.endswith("_impulse") and not_asked(theme):
                    was_w = NOT_ASKED if was == "cant_tell" else was_w
                    now_w = NOT_ASKED if now == "cant_tell" else now_w
                out.append(f"<tr><td>{label}</td><td>{e(words(field))}</td>"
                           f"<td class='mut'>{e(was_w)}</td><td>{e(now_w)}</td></tr>")
            out.append("</table></div>")

    out.append("<h2>How the pieces fit</h2>")
    for t in [d for d in derived if d in units]:
        o, spec = output_of(t), theme_spec(t, themes_cfg) or {}
        if not o:
            continue
        out.append(f"<div class='card'><h3>{e(spec.get('question') or _title(t))}</h3>"
                   f"<div class='small mut'>{e(_title(t))} desk · {e(state_text(o))} "
                   f"{_importance_pill(o.get('importance'))}</div>"
                   f"<p>{plain_of(o)}</p></div>")
    for t in synth:
        if output_of(t):
            out.append("<p class='small mut'>The synthesis desk’s full read:</p>"
                       f"<div class='syn'>{e(output_of(t).get('read', ''))}</div>")

    if rec is not None:
        out.append("<h2>How long each call has held</h2>")
        out.append("<div class='wrap'><table><tr><th>Desk</th><th>Call</th>"
                   "<th>Held for</th></tr>")
        for t in order:
            if row_of(t) is None:
                continue
            n = streak(conn, t, rec["edition"]["edition_id"])
            held = "new this edition" if n <= 1 else f"unchanged for {n} editions"
            out.append(f"<tr><td>{e(_title(t))}</td><td>{state_html(t, output_of(t))}</td>"
                       f"<td>{held}</td></tr>")
        out.append("</table></div>")

    out.append("<h2>Desk detail</h2>")
    for t in order:
        unit = units.get(t) or {}
        o, computed = output_of(t), unit.get("computed") or {}
        spec = theme_spec(t, themes_cfg) or {}
        row = row_of(t)
        quar = row is not None and row["quarantined"]
        if not o:
            out.append(f"<details class='desk' id='{e(t)}'><summary><b>{e(_title(t))}</b>"
                       f" — no read</summary><p class='mut'>"
                       f"{e(unit.get('error') or 'no output')}</p></details>")
            continue
        out.append(f"<details class='desk{' quar' if quar else ''}' id='{e(t)}'><summary>"
                   f"<b>{e(_title(t))}</b> — {state_html(t, o)} "
                   f"{_importance_pill(o.get('importance'))} {marks_of(t)}</summary>")
        if spec.get("question"):
            out.append(f"<div class='small mut'>{e(spec['question'])}</div>")
        if quar:
            out.append("<div class='banner bad'>Quarantined: this desk read text flagged as "
                       "possible prompt injection.</div>")
        out.append(f"<p><b>The desk’s full read:</b> {e(o.get('read', ''))}</p>")
        out.append("<p class='small'><b>Why this importance:</b> "
                   f"{e(o.get('importance_rationale', ''))}</p>")
        out.append(f"<p class='small mut'>Growth: {direction_html(t, 'growth_impulse')} · "
                   f"Inflation: {direction_html(t, 'inflation_impulse')} · "
                   f"{concept('Breadth', 'breadth')}: {e(words(o.get('measure_breadth')))} · "
                   f"{concept('Persistence', 'persistence')}: "
                   f"{e(words(o.get('persistence')))} · "
                   f"Status: {e(words(status_of(t)))}</p>")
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
        out.append(f"<details><summary>Evidence cited ({len(rows)})</summary>"
                   "<div class='wrap'><table><tr><th>What</th><th>Value</th><th>Position</th>"
                   "<th>Move</th><th>Cited as</th></tr>")
        for what, ref, value, pos, move, role in rows:
            out.append(f"<tr><td>{measure_cell(what, ref)}</td><td>{e(value)}</td>"
                       f"<td>{e(pos)}</td><td>{e(move)}</td><td class='mut'>{e(role)}</td></tr>")
        out.append("</table></div></details></details>")

    # --- LAYER 3: CHECK THIS ------------------------------------------------------------
    out.append("<div class='layer' id='check'>3 · Check this</div>")
    out.append("<h2>Automated check</h2>")
    if check_report is None:
        out.append(f"<p class='mut'>Did not run: {e(check_error or 'no report supplied')}</p>")
    else:
        all_f = [(t, f) for t in order for f in findings.get(t, [])]
        if not all_f:
            out.append("<p>No problems found.</p>")
        for hard, title, cls, note in (
                (True, "Definite problems", "hard", "Each is a real defect in that desk’s read."),
                (False, "Worth a look", "review",
                 "Heuristic checks; many turn out to be false alarms.")):
            items = [x for x in all_f if (x[1].get("severity") == "hard") == hard]
            if not items:
                continue
            out.append(f"<h3>{title} ({len(items)})</h3><p class='small mut'>{note}</p>")
            for t, f in items:
                code = f.get("code", "")
                out.append(f"<div class='find {cls}'><b>{e(_title(t))}</b> "
                           f"{e(_CHECK_WORDS.get(code, code))}."
                           f"<details><summary>technical detail</summary><code>{e(code)}</code> "
                           f"{e(f.get('message', ''))}</details></div>")

    out.append("<h2>Data freshness</h2>")
    out.append("<p class='small mut'>Official figures arrive weeks after the period they "
               "cover, and FRED dates a period by its first day, so “Q3 2026” is the latest "
               "GDP until the next release, not a stale one.</p>")
    fresh = _freshness_rows(units, lk)
    if fresh:
        out.append("<div class='wrap'><table><tr><th>Measure</th><th>Period covered</th>"
                   "<th>Published</th><th>Next release</th><th>Used by</th></tr>")
        for label, ref, period, published, nxt, desks in fresh:
            out.append(f"<tr><td>{measure_cell(label, ref)}</td><td>{e(period)}</td>"
                       f"<td>{e(published)}</td><td>{e(nxt)}</td>"
                       f"<td class='mut'>{e(', '.join(_title(d) for d in desks))}</td></tr>")
        out.append("</table></div>")

    if glossary:
        out.append("<h2 id='glossary'>Glossary</h2>")
        out.append("<p class='small mut'>Hover over a dotted-underlined term anywhere on the "
                   "page for its definition. “What it is” comes from FRED’s own series "
                   "notes where marked; the rest is written for this page.</p>")
        if g_concepts:
            out.append("<h3>Terms used on this page</h3><dl class='gloss'>")
            for key in sorted(g_concepts):
                out.append(f"<dt>{e(words(key))}</dt><dd>{e(g_concepts[key])}</dd>")
            out.append("</dl>")
        shown_states = [(t, g_states[t]) for t in order if g_states.get(t)]
        if shown_states:
            out.append("<h3>What each desk’s answers mean</h3><dl class='gloss'>")
            for t, slots in shown_states:
                out.append(f"<dt>{e(_title(t))}</dt><dd>" + "<br>".join(
                    f"<b>{e(words(s))}</b>: {e(d)}" for s, d in slots.items()) + "</dd>")
            out.append("</dl>")
        if cited_refs:
            out.append("<h3>Measures cited this edition</h3><dl class='gloss'>")
            for ref in sorted(cited_refs, key=lambda r: str(g_measures[r].get("label") or r)):
                entry = g_measures[ref]
                src = " <span class='mut small'>(FRED)</span>" if entry.get("what_source") else ""
                out.append(
                    f"<dt id='g-{e(ref)}'>{e(entry.get('label') or ref)} <code>{e(ref)}</code></dt>"
                    f"<dd><b>What it is:</b> {e(entry.get('what') or '—')}{src}<br>"
                    f"<b>Compared with:</b> {e(entry.get('compared_with') or '—')}<br>"
                    f"<b>How to read it:</b> {e(entry.get('how_to_read') or '—')}</dd>")
            out.append("</dl>")

    usage = interp.get("usage_total") or {}
    served = sorted({m for u in units.values() for p in (u.get("usage") or {}).values()
                     if isinstance(p, dict) for m in (p.get("served_models") or [])})
    out.append("<h2>About this edition</h2><ul class='small'>")
    out.append(f"<li>Files: <code>{e(interp.get('source_run', ''))}</code> and its "
               "interpretations.</li>")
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
    out.append("<li>Published model estimates are attributed to their publisher and never "
               "re-fitted. A published forecast is reported as a fact about that model.</li>")
    out.append("<li>This page loads nothing from the internet. Article addresses are shown "
               "as text, not links.</li></ul>")
    out.append("</main></body></html>")

    page = "\n".join(out)
    assert_no_remote(page)
    return page
