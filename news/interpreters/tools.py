"""Bounded tool registry for the stage-3 interpreter agents.

A desk works off its pre-fetched evidence; these tools SUPPLEMENT it when that
evidence is genuinely ambiguous. Only the RESEARCH pass gets them.

  * extended_history  LOCAL. Slices the snapshot's own `history`. Never fetches.
  * wikipedia_lookup  cheap background. Networked, point-in-time safe.
  * read_article      one shortlisted article by ID -- network + ~1500 tokens.

TWO KINDS OF LIMIT, not interchangeable. `TOOL_BUDGETS` here REFUSE, so the
model gets `budget_exhausted` and carries on; `interpret.py`'s global cap RAISES
and kills the unit, a runaway backstop only. Both in code, never in the prompt.

`read_article` TAKES AN ID, NEVER A URL. `prompt.build_article_index` fixes the
reachable set before the model runs, from data the model did not produce, so it
chooses WHICH pre-authorised page to open and never WHAT the destination is.

UNTRUSTED TEXT: bodies are sanitized upstream in `article.py` and fenced here;
wikipedia snippets are sanitized here, since nothing else touches them.
"""

from dataclasses import dataclass
from dataclasses import field as dc_field
from datetime import date, timedelta

from pydantic_ai import RunContext

from news.sources.article import fetch_article
from news.sources.sanitize import fence, sanitize
from news.sources.wikipedia import search_encyclopedia


@dataclass
class InterpreterDeps:
    """Per-BUCKET context handed to the tools.

    price_by_ticker: ticker -> the market entry (with its `history`).
    data: FRED snapshot section (group -> list of series entries with `history`).
    article_index: article id -> url, THIS bucket's allowlist (prompt.py's
        build_article_index). The security boundary for read_article: the model
        chooses WHICH of <=24 pre-authorised destinations, never WHAT the
        destination is.
    tool_calls: per-tool call counter, for the soft budgets below.

    The asymmetry is deliberate: `article_index` is bucket-scoped because it is a
    security boundary, while `price_by_ticker`/`data` stay snapshot-wide.
    `extended_history` is local and reads data the snapshot already sends to the
    provider, so narrowing it would be an analytical choice dressed as a security
    one. See DEVLOG 2026-07-30.
    """

    price_by_ticker: dict
    data: dict
    article_index: dict = dc_field(default_factory=dict)
    tool_calls: dict = dc_field(default_factory=dict)


# The WORKING budget: interpret.DEFAULT_TOOL_CALLS_LIMIT is derived from this
# sum, so raising one here also raises the global backstop.
TOOL_BUDGETS = {
    "extended_history": 3,   # local, no network, effectively free
    "wikipedia_lookup": 2,
    "read_article": 2,       # the expensive one: network + ~1500 tokens each
}

# Truncation belongs HERE, not in article.py: the cache keeps the FULL body for a
# later grounding check while the model gets a bounded slice.
MAX_ARTICLE_CHARS = 6000

ERROR_BUDGET = "budget_exhausted"


def _budget_ok(deps: InterpreterDeps, tool: str) -> bool:
    used = deps.tool_calls.get(tool, 0)
    if used >= TOOL_BUDGETS.get(tool, 0):
        return False
    deps.tool_calls[tool] = used + 1
    return True


# --- Local, pandas-free history math -------------------------------------------
# DO NOT consolidate these into market.py, despite the "shared price math lives in
# market.py" convention. market.py imports pandas + yfinance, so importing it here
# puts the whole stage-2 stack back into the PAID process and trips run.py
# --self-test's import guard. Nor are they duplicates: market.py operates on a
# pd.Series, these on the snapshot's JSON-native [['YYYY-MM-DD', value], ...].


def _slice_history(history: list, lookback_days: int, as_of: date | None) -> list:
    """Return the [date_str, value] rows within `lookback_days` of the latest
    (or `as_of`, if given) date. History rows are ['YYYY-MM-DD', value]."""
    if not history:
        return []
    anchor = as_of
    if anchor is None:
        try:
            anchor = date.fromisoformat(history[-1][0][:10])
        except (ValueError, IndexError, TypeError):
            return []
    cutoff = anchor - timedelta(days=lookback_days)
    out = []
    for row in history:
        try:
            d = date.fromisoformat(str(row[0])[:10])
        except (ValueError, IndexError, TypeError):
            continue
        if cutoff <= d <= anchor:
            out.append(row)
    return out


def _available_days(history: list) -> int | None:
    """Span in days between the first and last parseable date, or None if fewer
    than two rows carry one. Lets extended_history say it gave less than asked."""
    dates = []
    for row in history:
        try:
            dates.append(date.fromisoformat(str(row[0])[:10]))
        except (ValueError, IndexError, TypeError):
            continue
    if len(dates) < 2:
        return None
    return (max(dates) - min(dates)).days


def _summarize(rows: list) -> dict:
    """Compress a slice to bounded stats -- never dump the raw array into the
    model context. Values may be None on missing days."""
    vals = [(d, v) for d, v in rows if v is not None]
    if not vals:
        return {"n": 0}
    nums = [v for _, v in vals]
    first_d, first_v = vals[0]
    last_d, last_v = vals[-1]
    return {
        "n": len(vals),
        "start": {"date": first_d, "value": first_v},
        "latest": {"date": last_d, "value": last_v},
        "min": min(nums),
        "max": max(nums),
        "mean": sum(nums) / len(nums),
        "change_over_window": last_v - first_v,
    }


def extended_history(ctx: RunContext[InterpreterDeps], ref: str, lookback_days: int = 365) -> dict:
    """Summarize a longer history window for one ref than the anchor ladder
    covers. `ref` is a market ticker (e.g. 'GC=F') or a FRED series id (e.g.
    'DGS10'). Returns bounded stats (start/latest/min/max/mean/change), NOT the
    raw series. Local only -- no network, point-in-time safe. Use it to judge
    whether today's move is unusual over a longer horizon than the ladder shows.

    Retrieval keeps a bounded window, so a request beyond it returns what exists
    and says so: `truncated: true` plus `requested_days`/`available_days`."""
    deps = ctx.deps
    if not _budget_ok(deps, "extended_history"):
        return {"ref": ref, "error": ERROR_BUDGET}
    entry = deps.price_by_ticker.get(ref)
    if entry is None:
        for group_entries in deps.data.values():
            for e in group_entries:
                if e.get("id") == ref:
                    entry = e
                    break
            if entry is not None:
                break
    if entry is None:
        return {"ref": ref, "error": "unknown ref (not a known price ticker or FRED series id)"}
    history = entry.get("history")
    if not history:
        return {"ref": ref, "error": "no history retained for this ref"}
    rows = _slice_history(history, lookback_days, as_of=None)
    out = {"ref": ref, "lookback_days": lookback_days, **_summarize(rows)}

    # A model cannot tell "flat for a decade" from "we only kept two years", so
    # the shortfall is stated -- the same discipline as read_article's truncation.
    #
    # Prefer the window retrieval ACTUALLY REQUESTED over the span between the
    # first and last observations. They differ by up to one observation interval,
    # which is nothing on a daily series and a full month on a monthly one -- so
    # the span-based test called a monthly series truncated at exactly the window
    # we retain, and a hedge that fires every time stops carrying information.
    # Price entries have no stamp, so the span remains the fallback.
    window = entry.get("history_window_days")
    available = window if isinstance(window, int) else _available_days(history)
    if available is not None and available < lookback_days:
        out["requested_days"] = lookback_days
        out["available_days"] = available
        out["truncated"] = True
        out["note"] = (
            f"Only {available} days of history are retained for this ref, fewer than "
            f"the {lookback_days} requested. These stats cover the retained window "
            f"ONLY -- do not read them as covering the full period you asked for."
        )
    return out


def wikipedia_lookup(ctx: RunContext[InterpreterDeps], query: str, limit: int = 3) -> list[dict]:
    """Look up encyclopedic background on a term/entity/event (definitions,
    context). Returns up to `limit` {title, snippet, pageid} hits. Use for
    background you lack, NOT to discover today's news (that is already in the
    clusters). Networked but cheap and point-in-time-safe."""
    if not _budget_ok(ctx.deps, "wikipedia_lookup"):
        return [{"error": ERROR_BUDGET}]

    # These never pass through trafilatura, so sanitize's carrier check is the
    # PRIMARY control here rather than a backstop. Labelled by field rather than
    # fenced -- on snippets this short the fence would exceed the content.
    hits = []
    for hit in search_encyclopedia(query, limit=limit):
        snippet, flags = sanitize(hit.get("snippet") or "",
                                  channel="wikipedia_snippet",
                                  ref=str(hit.get("title") or ""))
        title, title_flags = sanitize(hit.get("title") or "",
                                      channel="wikipedia_title",
                                      ref=str(hit.get("pageid") or ""))
        entry = {**hit, "title": title, "snippet": snippet}
        if flags or title_flags:
            entry["injection_flags"] = sorted(set(flags) | set(title_flags))
        hits.append(entry)
    return hits


def read_article(ctx: RunContext[InterpreterDeps], article_id: str) -> dict:
    """Read the full text of ONE article listed in the NEWS CLUSTERS block above.

    `article_id` is the bracketed id shown against a title, e.g. '3.2' (cluster
    3, article 2) -- NOT a URL. Use when a headline's substance actually matters
    to your read and the title alone cannot settle it. Returns
    {id, ok, source, chars, text} on success, or {id, ok: false, reason} where
    reason is one of: blocked_by_policy, fetch_failed, not_an_article,
    budget_exhausted. A failure means you did NOT read it -- say so rather than
    inferring content from the headline.
    """
    deps = ctx.deps
    aid = (article_id or "").strip().strip("[]")

    # Resolve against THIS bucket's allowlist. The model never supplies a url, so
    # there is no arbitrary destination to validate: the reachable set was fixed
    # before the model ran, from data the model did not produce.
    url = deps.article_index.get(aid)
    if url is None:
        return {"id": aid, "ok": False, "reason": "blocked_by_policy",
                "detail": "unknown article id for this bucket"}

    if not _budget_ok(deps, "read_article"):
        return {"id": aid, "ok": False, "reason": ERROR_BUDGET}

    res = fetch_article(url)
    if not res.ok:
        # res.error is already a coarse taxonomy code; res.detail is local-only
        # and deliberately NOT returned (blind SSRF reads response differentials).
        return {"id": aid, "ok": False, "reason": res.error}

    text = res.text or ""
    truncated = len(text) > MAX_ARTICLE_CHARS
    if truncated:
        # A silently cut article reads as complete, and the model will then
        # characterise a story whose second half it never saw.
        text = (text[:MAX_ARTICLE_CHARS]
                + f"\n\n[TRUNCATED after {MAX_ARTICLE_CHARS} characters of "
                  f"{len(res.text or '')} total -- you have NOT seen the full article]")

    # FENCE LAST. Truncating a fenced body severs the closing marker -- the
    # failure the nonce exists to prevent, self-inflicted. The body is already
    # sanitized by article.py; this only labels it.
    return {"id": aid, "ok": True, "source": _domain_of(url),
            "chars": res.chars, "truncated": truncated,
            "injection_flags": res.injection_flags,
            "text": fence(text, "ARTICLE")}


def _domain_of(url: str) -> str:
    from urllib.parse import urlsplit
    return (urlsplit(url).hostname or "").removeprefix("www.")


def _run_selftest() -> bool:
    """Offline self-test for the local history math. No network, no model, no
    RunContext -- extended_history reads only `ctx.deps`, so a stand-in with that
    one attribute is enough."""
    from types import SimpleNamespace

    passed = True

    def _check(ok: bool, label: str, detail: str = "") -> None:
        nonlocal passed
        passed &= bool(ok)
        print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" -- {detail}" if detail and not ok else ""))

    # ~2 years retained, which is what retrieval actually keeps.
    start = date(2024, 8, 1)
    hist = [[(start + timedelta(days=i)).isoformat(), 100.0 + i * 0.01] for i in range(0, 730, 7)]

    _check(_available_days(hist) == 728, "_available_days spans first to last row",
           f"got {_available_days(hist)}")
    _check(_available_days([]) is None and _available_days([["bad", 1]]) is None,
           "_available_days is None when fewer than two rows carry a usable date")

    def _deps():
        return SimpleNamespace(price_by_ticker={"XX=F": {"history": hist}}, data={},
                               article_index={}, tool_calls={})

    within = extended_history(SimpleNamespace(deps=_deps()), "XX=F", lookback_days=365)
    _check("truncated" not in within,
           "a window INSIDE the retained history is not flagged truncated", f"got {within}")
    _check(within.get("n", 0) > 0, "...and returns real stats", f"got {within}")

    # THE BUG THIS GUARDS: a request beyond the retained window used to be
    # answered silently from whatever was kept.
    beyond = extended_history(SimpleNamespace(deps=_deps()), "XX=F", lookback_days=3650)
    _check(beyond.get("truncated") is True,
           "a window BEYOND the retained history is flagged truncated", f"got {beyond}")
    _check(beyond.get("requested_days") == 3650 and beyond.get("available_days") == 728,
           "...and reports what was asked for alongside what exists", f"got {beyond}")
    note = beyond.get("note", "")
    _check("3650" in note and "728" in note,
           "...with a note naming BOTH counts, not just a boolean the model may ignore",
           f"got {note!r}")

    # --- the RETAINED WINDOW is stated by retrieval, not inferred from the rows.
    # A monthly series' first print lands up to a month inside its own window, so
    # the span between observations understates what was fetched -- which called
    # PAYEMS truncated at exactly the 1460 days we keep for it. A hedge that
    # fires on every call stops carrying information, so this is not cosmetic.
    m_start = date(2022, 9, 1)
    monthly = [[(m_start + timedelta(days=30 * i)).isoformat(), 150000.0 + i * 100]
               for i in range(48)]
    fred_entry = {"id": "PAYEMS_X", "freq": "monthly",
                  "history": monthly, "history_window_days": 1460}

    def _fdeps():
        return SimpleNamespace(price_by_ticker={}, data={"g": [fred_entry]},
                               article_index={}, tool_calls={})

    _check(_available_days(monthly) < 1460,
           "the observation SPAN is shorter than the fetched window -- the "
           "condition that produced the false positive",
           f"span {_available_days(monthly)}")
    at_window = extended_history(SimpleNamespace(deps=_fdeps()), "PAYEMS_X",
                                 lookback_days=1460)
    _check("truncated" not in at_window,
           "asking for EXACTLY the retained window is not truncated, even though "
           "the first observation sits a month inside it", f"got {at_window}")
    over = extended_history(SimpleNamespace(deps=_fdeps()), "PAYEMS_X",
                            lookback_days=3650)
    _check(over.get("truncated") is True and over.get("available_days") == 1460,
           "...while a genuine overreach reports the WINDOW RETRIEVAL ASKED FOR, "
           "not the narrower span between prints", f"got {over}")

    # The budget still REFUSES rather than raising, unchanged by the above.
    deps = _deps()
    ctx = SimpleNamespace(deps=deps)
    for _ in range(TOOL_BUDGETS["extended_history"]):
        extended_history(ctx, "XX=F")
    _check(extended_history(ctx, "XX=F").get("error") == ERROR_BUDGET,
           "the per-tool budget refuses past its cap")

    print(f"\n[tools self-test] {'ALL PASSED' if passed else 'SOME FAILED'}")
    return passed


if __name__ == "__main__":
    import sys

    sys.exit(0 if _run_selftest() else 1)
