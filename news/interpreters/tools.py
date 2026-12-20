"""The research pass's tools. The tool docstrings below are sent to the model.

  * extended_history  local slice of the snapshot's history; no network.
  * wikipedia_lookup  background search.
  * read_article      one shortlisted article, by ID, never by URL.

Per-tool budgets REFUSE (the model is told `budget_exhausted`); interpret.py's
global cap RAISES as a backstop.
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
    """Context handed to the tools.

    article_index: article id -> url for this desk only; the security boundary
        for read_article. Price and FRED data are snapshot-wide (DEVLOG 2026-07-30).
    tool_calls: per-tool call counter.
    """

    price_by_ticker: dict
    data: dict
    article_index: dict = dc_field(default_factory=dict)
    tool_calls: dict = dc_field(default_factory=dict)


# interpret.DEFAULT_TOOL_CALLS_LIMIT is derived from this sum.
TOOL_BUDGETS = {
    "extended_history": 3,
    "wikipedia_lookup": 2,
    "read_article": 2,
}

# The cache keeps the full body; the model gets this much.
MAX_ARTICLE_CHARS = 6000

ERROR_BUDGET = "budget_exhausted"


def _budget_ok(deps: InterpreterDeps, tool: str) -> bool:
    used = deps.tool_calls.get(tool, 0)
    if used >= TOOL_BUDGETS.get(tool, 0):
        return False
    deps.tool_calls[tool] = used + 1
    return True


# --- History math, kept out of market.py so this process never imports pandas.


def _slice_history(history: list, lookback_days: int, as_of: date | None) -> list:
    """Rows within `lookback_days` of the latest date (or `as_of`)."""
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
    """Days between the first and last dated rows, or None."""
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
    """Summary stats for a slice, never the raw rows."""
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

    # Say when less history exists than was asked for. Use the window retrieval
    # requested, not the span of observations (a monthly series' span falls
    # short of its window); prices have no stamp, so fall back to the span.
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

    # Sanitized here (nothing upstream touches snippets); labelled, not fenced.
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

    # The model supplies an id; the url comes from an allowlist fixed beforehand.
    url = deps.article_index.get(aid)
    if url is None:
        return {"id": aid, "ok": False, "reason": "blocked_by_policy",
                "detail": "unknown article id for this bucket"}

    if not _budget_ok(deps, "read_article"):
        return {"id": aid, "ok": False, "reason": ERROR_BUDGET}

    res = fetch_article(url)
    if not res.ok:
        # Coarse code only: res.detail could leak response differences (SSRF).
        return {"id": aid, "ok": False, "reason": res.error}

    text = res.text or ""
    truncated = len(text) > MAX_ARTICLE_CHARS
    if truncated:
        # Mark truncation so the model knows it did not see the whole article.
        text = (text[:MAX_ARTICLE_CHARS]
                + f"\n\n[TRUNCATED after {MAX_ARTICLE_CHARS} characters of "
                  f"{len(res.text or '')} total -- you have NOT seen the full article]")

    # Fence after truncating, or the closing marker would be cut off.
    return {"id": aid, "ok": True, "source": _domain_of(url),
            "chars": res.chars, "truncated": truncated,
            "injection_flags": res.injection_flags,
            "text": fence(text, "ARTICLE")}


def _domain_of(url: str) -> str:
    from urllib.parse import urlsplit
    return (urlsplit(url).hostname or "").removeprefix("www.")


def _run_selftest() -> bool:
    """Offline tests of the history math and budgets."""
    from types import SimpleNamespace

    passed = True

    def _check(ok: bool, label: str, detail: str = "") -> None:
        nonlocal passed
        passed &= bool(ok)
        print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" -- {detail}" if detail and not ok else ""))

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

    # A request beyond the kept window must say so.
    beyond = extended_history(SimpleNamespace(deps=_deps()), "XX=F", lookback_days=3650)
    _check(beyond.get("truncated") is True,
           "a window BEYOND the retained history is flagged truncated", f"got {beyond}")
    _check(beyond.get("requested_days") == 3650 and beyond.get("available_days") == 728,
           "...and reports what was asked for alongside what exists", f"got {beyond}")
    note = beyond.get("note", "")
    _check("3650" in note and "728" in note,
           "...with a note naming BOTH counts, not just a boolean the model may ignore",
           f"got {note!r}")

    # A monthly series at exactly its kept window is not truncated.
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

    # The budget refuses rather than raising.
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
