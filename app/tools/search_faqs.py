"""Handler and description for the search_faqs tool."""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.db.tables import Faq, FaqAudience
from app.envelope import ErrorCode, ToolError
from app.tools.context import ToolContext

SEARCH_FAQS_DESCRIPTION = (
    "Search Alcovia program FAQs to answer policy, schedule, payment, or app questions. "
    "Call this before stating any program rule (notice periods, refunds, winter break, workshops, retention policy). "
    "Do not call this for a specific student's sessions or roadmap. "
    "Arguments: `query` (required non-empty search text, e.g. \"how long is a mentor session\"). "
    "How to read output: results are ordered by relevance and newest `updated_at` first. "
    "When duplicate questions exist in the database, only the most recently updated entry is returned so superseded policies are omitted. "
    "Internal FAQs are returned only to coaches and hidden from teens and parents. "
    "Errors: `forbidden` (403) if caller is unknown or mismatches role; `invalid_request` (400) if `query` is empty."
)

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "are",
        "can",
        "do",
        "does",
        "for",
        "how",
        "i",
        "if",
        "in",
        "is",
        "my",
        "of",
        "on",
        "the",
        "there",
        "to",
        "what",
        "when",
        "where",
        "with",
    }
)


class SearchFaqsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(
        description='Non-empty search query, e.g. "how long is a mentor session".'
    )


def _tokenise(text: str) -> set[str]:
    return set(_TOKEN_RE.findall(text.lower()))


def _score_faq(
    query_clean: str,
    content_tokens: set[str],
    faq: Faq,
) -> tuple[int, int, int] | None:
    q_tokens = _tokenise(faq.question)
    a_tokens = _tokenise(faq.answer)
    q_hits = sum(1 for tok in content_tokens if tok in q_tokens or f"{tok}s" in q_tokens)
    a_hits = sum(1 for tok in content_tokens if tok in a_tokens or f"{tok}s" in a_tokens)
    total_hits = sum(
        1
        for tok in content_tokens
        if tok in q_tokens or f"{tok}s" in q_tokens or tok in a_tokens or f"{tok}s" in a_tokens
    )
    # Require every significant query term to match so partial single-word overlaps
    # (e.g. "retention discount" -> sibling discount) return empty instead of wrong answers.
    if total_hits < len(content_tokens):
        return None
    exact_q_bonus = 1 if query_clean in faq.question.lower() else 0
    return (q_hits, exact_q_bonus, total_hits * 10 + a_hits)


def _latest_faqs_by_question(ctx: ToolContext) -> list[Faq]:
    stmt = select(Faq)
    # REQ-2.5 / REQ-7.6: hide coach-only internal FAQs (F020, F021) from teens and parents.
    if not ctx.scope.can_view_internal_faqs:
        stmt = stmt.where(Faq.audience == FaqAudience.ALL)

    # REQ-5.5.3: for repeated questions (F002/F017, F003/F018), keep only newest updated_at.
    latest_by_question: dict[str, Faq] = {}
    for faq in ctx.db.scalars(stmt):
        q_norm = " ".join(faq.question.strip().lower().split())
        existing = latest_by_question.get(q_norm)
        if existing is None or (faq.updated_at, faq.faq_id) > (
            existing.updated_at,
            existing.faq_id,
        ):
            latest_by_question[q_norm] = faq
    return list(latest_by_question.values())


def _rank_matching_faqs(query_clean: str, candidates: list[Faq]) -> list[Faq]:
    all_tokens = _tokenise(query_clean)
    content_tokens = all_tokens - _STOPWORDS or all_tokens
    scored: list[tuple[tuple[int, int, int], Faq]] = []
    for faq in candidates:
        score = _score_faq(query_clean, content_tokens, faq)
        if score is not None:
            scored.append((score, faq))

    if scored:
        max_q_hits = max(score[0] for score, _ in scored)
        # Drop partial hits when a FAQ matches every content keyword in its question.
        if max_q_hits == len(content_tokens):
            scored = [(score, faq) for score, faq in scored if score[0] == max_q_hits]

    scored.sort(
        key=lambda item: (item[0], item[1].updated_at, item[1].faq_id),
        reverse=True,
    )
    return [faq for _, faq in scored]


def handle_search_faqs(ctx: ToolContext, args: SearchFaqsArgs) -> dict[str, Any]:
    """Return FAQ entries matching the query filtered by caller audience."""
    query_clean = " ".join(args.query.strip().lower().split())
    if not query_clean:
        raise ToolError(ErrorCode.INVALID_REQUEST, "query must not be empty")

    ranked = _rank_matching_faqs(query_clean, _latest_faqs_by_question(ctx))
    return {
        "results": [
            {
                "faq_id": faq.faq_id,
                "question": faq.question,
                "answer": faq.answer,
                "updated_at": faq.updated_at.isoformat(),
            }
            for faq in ranked
        ]
    }
