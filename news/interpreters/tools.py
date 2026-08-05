"""Bounded tool registry for the stage-3 interpreter agents.

An interpreter works off the pre-fetched bucket data by default; these tools let
it SUPPLEMENT that only when the evidence is genuinely ambiguous -- an analyst
reaching for more, not a free-roaming browser. Only the RESEARCH pass gets them;
the judgment model has no tools at all.

  * extended_history  LOCAL, no network. The snapshot already carries each
                      price/FRED series' raw daily `history`; this summarizes a
                      longer lookback than the anchor's standard ladder ("is
                      today's move big versus the last year?"). No lookahead risk.
  * wikipedia_lookup  cheap encyclopedic background. Networked but point-in-time
                      safe, unlike a live web search.
  * read_article      the full text of ONE shortlisted article, by ID -- see
                      below. The expensive one: network + ~1500 tokens.

TWO KINDS OF LIMIT, and they are not interchangeable:
  * PER-TOOL budgets live HERE (TOOL_BUDGETS) and REFUSE -- the model gets
    `budget_exhausted` back and can carry on. pydantic-ai's UsageLimits is one
    global number that RAISES, killing the whole bucket, and cannot tell a free
    local slice from a paid fetch.
  * The global cap stays in interpret.py as a runaway-loop backstop.
Both live in code, never in the prompt (the MAX_BYTES_BILLED posture).

read_article TAKES AN ID, NEVER A URL. `prompt.build_article_index` fixes the
reachable set (<=24 per bucket) before the model runs, from data the model did
not produce, so the model chooses WHICH pre-authorised page to open and never
WHAT the destination is. That is what keeps a whole class of injection/SSRF
attacks structurally absent rather than merely filtered.

UNTRUSTED TEXT. Article bodies and wikipedia snippets are written by strangers.
Bodies are sanitized upstream in article.py (before caching) and fenced here;
snippets are sanitized here, since nothing else touches them. See
news/sources/sanitize.py.

Deferred: a credibility-wrapped, as_of-bounded `web_search`. It must be a custom
function we own -- native/model grounding is a black box that cannot be filtered
through source_tiers.yaml or bounded to the snapshot date.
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

    NOTE the deliberate asymmetry: `article_index` is bucket-scoped because it is
    a security boundary, while `price_by_ticker`/`data` stay snapshot-wide. That
    was settled 2026-07-30 -- extended_history is local, reads already-public
    data the snapshot already sends to the provider, and a live run showed all 8
    tool lookups were in-bucket anyway. Narrowing it would be an analytical
    choice dressed up as a security one.
    """

    price_by_ticker: dict
    data: dict
    article_index: dict = dc_field(default_factory=dict)
    tool_calls: dict = dc_field(default_factory=dict)


# Per-tool soft caps -- these REFUSE rather than raise (see the module docstring),
# and they are the WORKING budget: interpret.DEFAULT_TOOL_CALLS_LIMIT is derived
# from their sum, so raising one here also raises the global backstop.
TOOL_BUDGETS = {
    "extended_history": 3,   # local, no network, effectively free
    "wikipedia_lookup": 2,
    "read_article": 2,       # the expensive one: network + ~1500 tokens each
}

# Truncation happens HERE, not in article.py: the cache keeps the FULL body (so a
# later grounding check sees everything the fetch retrieved) while the model gets
# a bounded slice. ~6000 chars ~= 1500 tokens -- a full typical news article,
# clipping only long features.
MAX_ARTICLE_CHARS = 6000

ERROR_BUDGET = "budget_exhausted"


def _budget_ok(deps: InterpreterDeps, tool: str) -> bool:
    used = deps.tool_calls.get(tool, 0)
    if used >= TOOL_BUDGETS.get(tool, 0):
        return False
    deps.tool_calls[tool] = used + 1
    return True


# --- Local, pandas-free history math -------------------------------------------
# DO NOT consolidate the two helpers below into news/sources/market.py. CLAUDE.md's
# "shared price-math lives in market.py" convention does NOT apply here, and
# following it would be a real regression: market.py imports pandas + yfinance, so
# importing it from this module puts the whole stage-2 stack back into the PAID
# stage-3 process -- undoing the least-privilege work of 2026-07-30 and tripping
# run.py --self-test's import guard with an error that points nowhere near here.
# They are not duplicates either: market.py's helpers operate on a pd.Series
# (stage 2 already holds a DataFrame), while these operate on the snapshot's
# JSON-native [['YYYY-MM-DD', value], ...] rows. Same kind of work, deliberately
# different representation, so stage 3 needs no pandas at all.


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


def _summarize(rows: list) -> dict:
    """Compress a history slice to bounded stats (never dump the raw array into
    the model context -- token discipline). Values may be None on missing days."""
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
    """Summarize a longer price/data history window for one ref than the anchor
    ladder covers. `ref` is a market ticker (e.g. 'GC=F') or a FRED series id
    (e.g. 'DGS10'). Returns bounded stats over the window (start/latest/min/max/
    mean/change), NOT the raw series. Local only -- no network, point-in-time
    safe. Use when you need to judge whether today's move is unusual over a
    longer horizon than the standard ladder shows."""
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
    return {"ref": ref, "lookback_days": lookback_days, **_summarize(rows)}


def wikipedia_lookup(ctx: RunContext[InterpreterDeps], query: str, limit: int = 3) -> list[dict]:
    """Look up encyclopedic background on a term/entity/event (definitions,
    context). Returns up to `limit` {title, snippet, pageid} hits. Use for
    background you lack, NOT to discover today's news (that is already in the
    clusters). Networked but cheap and point-in-time-safe."""
    if not _budget_ok(ctx.deps, "wikipedia_lookup"):
        return [{"error": ERROR_BUDGET}]

    # Anyone can edit Wikipedia, and these snippets go straight into the research
    # model's context. Unlike article bodies they never pass through trafilatura,
    # so sanitize's carrier check is the PRIMARY control here, not a backstop.
    # Snippets are short and structured, so they are labelled by field rather
    # than fenced -- the fence overhead would exceed the content.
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

    # Resolve against THIS bucket's allowlist. The model never supplies a url,
    # so there is no arbitrary destination to validate -- the set of reachable
    # hosts was fixed before the model ran, from data the model did not produce.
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
        # Truncation must be VISIBLE. A silently cut article reads as complete,
        # and the model will characterise a story whose second half it never saw.
        text = (text[:MAX_ARTICLE_CHARS]
                + f"\n\n[TRUNCATED after {MAX_ARTICLE_CHARS} characters of "
                  f"{len(res.text or '')} total -- you have NOT seen the full article]")

    # FENCE LAST, after truncation. Fencing first and truncating after would cut
    # off the closing marker, leaving the fence unterminated -- exactly the
    # failure the nonce exists to prevent, self-inflicted. The body is already
    # sanitized (article.py does it before caching); this only labels it.
    return {"id": aid, "ok": True, "source": _domain_of(url),
            "chars": res.chars, "truncated": truncated,
            "injection_flags": res.injection_flags,
            "text": fence(text, "ARTICLE")}


def _domain_of(url: str) -> str:
    from urllib.parse import urlsplit
    return (urlsplit(url).hostname or "").removeprefix("www.")
