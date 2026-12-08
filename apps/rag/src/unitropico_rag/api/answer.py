from typing import Literal, Protocol
from urllib.parse import quote

from fastapi import APIRouter, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from unitropico_rag.domain.answer import (
    AbstentionReason,
    AnswerDiagnostics,
    AnswerQuery,
    AnswerResult,
    ConversationTurn,
)

# Response headers read by apps/api (WP-R1); the JSON body stays contract v1.
SERVER_TIMING = "Server-Timing"
USAGE_TOTAL_TOKENS = "X-Usage-Total-Tokens"
RETRIEVAL_QUESTION = "X-Retrieval-Question"
# Bound on the decoded retrieval question carried in the header.
MAX_HEADER_QUESTION_CHARS = 500


def diagnostic_headers(diagnostics: AnswerDiagnostics | None) -> dict[str, str]:
    """Encode phase timings, token totals and the retrieval question as headers.

    - ``Server-Timing: rewrite;dur=12, retrieval;dur=340, generation;dur=2100,
      validation;dur=5`` (integer milliseconds, only phases that ran).
    - ``X-Usage-Total-Tokens: 5321`` (generation + rewrite), absent if unknown.
    - ``X-Retrieval-Question``: percent-encoded UTF-8 (``quote(..., safe="")``,
      ASCII only) of at most 500 code points, only when retrieval used a text
      different from the student's question and no history (standalone
      short-question or weak-retrieval rewrite); follow-ups never emit it.
    """
    if diagnostics is None:
        return {}
    headers: dict[str, str] = {}
    phases = (
        ("rewrite", diagnostics.rewrite_ms),
        ("retrieval", diagnostics.retrieval_ms),
        ("generation", diagnostics.generation_ms),
        ("validation", diagnostics.validation_ms),
    )
    timing = ", ".join(
        f"{name};dur={max(0, round(value))}"
        for name, value in phases
        if value is not None
    )
    if timing:
        headers[SERVER_TIMING] = timing
    if diagnostics.total_tokens is not None:
        headers[USAGE_TOTAL_TOKENS] = str(diagnostics.total_tokens)
    if diagnostics.retrieval_question:
        text = diagnostics.retrieval_question[:MAX_HEADER_QUESTION_CHARS]
        headers[RETRIEVAL_QUESTION] = quote(text, safe="")
    return headers


class AnswerPort(Protocol):
    """Answer one validated query."""

    async def query(self, query: AnswerQuery) -> AnswerResult:
        """Return answered, abstained or unavailable."""
        ...


class TurnRequest(BaseModel):
    """One prior conversation turn; privileged roles are not accepted."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=2000)

    @field_validator("content")
    @classmethod
    def reject_blank(cls, value: str) -> str:
        """Reject whitespace-only turns."""
        if not value.strip():
            raise ValueError("content must not be whitespace-only")
        return value


class AnswerRequest(BaseModel):
    """Contract v1 request: trimmed question (1–500) and up to 6 history turns."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    question: str = Field(min_length=1, max_length=500)
    history: list[TurnRequest] = Field(default_factory=list, max_length=6)

    @field_validator("question", mode="before")
    @classmethod
    def trim_question(cls, value: object) -> object:
        """Strip surrounding whitespace before checking length."""
        return value.strip() if isinstance(value, str) else value


class CitationResponse(BaseModel):
    """Catalog-attested citation; only the verified quote originates in the model."""

    model_config = ConfigDict(strict=True, extra="forbid")
    chunk_id: str
    document_id: str
    document_title: str
    version_id: str
    version_label: str | None
    section: str | None
    page_start: int
    page_end: int
    quote: str


class AnswerResponse(BaseModel):
    """Contract v1 200 body: answered or abstained."""

    model_config = ConfigDict(strict=True, extra="forbid")
    status: Literal["answered", "abstained"]
    answer: str | None
    reason: AbstentionReason | None
    citations: list[CitationResponse]
    referral: str | None


class UnavailableResponse(BaseModel):
    """Contract v1 503 body."""

    model_config = ConfigDict(strict=True, extra="forbid")
    status: Literal["unavailable"] = "unavailable"
    referral: str


def create_answer_router(service: AnswerPort) -> APIRouter:
    """Bind POST /answer to an explicitly composed answer service."""
    router = APIRouter()

    @router.post(
        "/answer",
        response_model=AnswerResponse,
        responses={503: {"model": UnavailableResponse, "description": "Unavailable"}},
    )
    async def answer(
        payload: AnswerRequest, response: Response
    ) -> AnswerResponse | JSONResponse:
        """Answer with citations (200), abstain with a reason (200) or 503.

        Diagnostics travel only in response headers (``diagnostic_headers``).
        """
        result = await service.query(
            AnswerQuery(
                question=payload.question,
                history=tuple(
                    ConversationTurn(role=turn.role, content=turn.content)
                    for turn in payload.history
                ),
            )
        )
        headers = diagnostic_headers(result.diagnostics)
        if result.status == "unavailable":
            body = UnavailableResponse(referral=result.referral or "")
            return JSONResponse(
                status_code=503, content=body.model_dump(), headers=headers
            )
        response.headers.update(headers)
        return AnswerResponse(
            status=result.status,
            answer=result.answer,
            reason=result.reason,
            citations=[
                CitationResponse(
                    chunk_id=item.chunk_id,
                    document_id=item.document_id,
                    document_title=item.document_title,
                    version_id=item.version_id,
                    version_label=item.version_label,
                    section=item.section,
                    page_start=item.page_start,
                    page_end=item.page_end,
                    quote=item.quote,
                )
                for item in result.citations
            ],
            referral=result.referral,
        )

    return router
