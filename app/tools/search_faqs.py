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
    "Duplicate questions can appear when policies changed over time—always prefer the newest `updated_at` entry. "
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
    if total_hits == 0:
        return None
    exact_q_bonus = 1 if query_clean in faq.question.lower() else 0
    return (q_hits, exact_q_bonus, total_hits * 10 + a_hits)


def handle_search_faqs(ctx: ToolContext, args: SearchFaqsArgs) -> dict[str, Any]:
    """Return FAQ entries matching the query filtered by caller audience."""
    query_clean = " ".join(args.query.strip().lower().split())
    if not query_clean:
        raise ToolError(ErrorCode.INVALID_REQUEST, "query must not be empty")

    all_tokens = _tokenise(query_clean)
    content_tokens = all_tokens - _STOPWORDS or all_tokens

    stmt = select(Faq)
    if not ctx.scope.can_view_internal_faqs:
        stmt = stmt.where(Faq.audience == FaqAudience.ALL)

    scored: list[tuple[tuple[int, int, int], Faq]] = []
    for faq in ctx.db.scalars(stmt):
        score = _score_faq(query_clean, content_tokens, faq)
        if score is not None:
            scored.append((score, faq))

    if scored:
        max_q_hits = max(score[0] for score, _ in scored)
        # If a FAQ matches every content keyword in its question, drop weak partial hits.
        if max_q_hits == len(content_tokens):
            scored = [(score, faq) for score, faq in scored if score[0] == max_q_hits]

    scored.sort(
        key=lambda item: (
            item[0],
            item[1].updated_at,
            item[1].faq_id,
        ),
        reverse=True,
    )
    return {
        "results": [
            {
                "faq_id": faq.faq_id,
                "question": faq.question,
                "answer": faq.answer,
                "updated_at": faq.updated_at.isoformat(),
            }
            for _, faq in scored
        ]
    }
