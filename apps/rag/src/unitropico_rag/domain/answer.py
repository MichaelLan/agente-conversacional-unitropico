from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, ConfigDict

from unitropico_rag.domain.generation import TokenUsage

AbstentionReason = Literal[
    "no_evidence",
    "model_abstained",
    "invalid_output",
    "invalid_citation",
    "stale_source",
    "out_of_scope",
    "small_talk",
]

# Reasons decided before any LLM or provider call (generation_attempted=False).
PRE_GENERATION_REASONS: frozenset[str] = frozenset({"no_evidence", "small_talk"})

# How the retrieval question is built from the current question and history:
# "none" (current question only), "concat" (cost-free heuristic) or "rewrite"
# (standalone reformulation by the chat model, one extra call per follow-up).
FollowupStrategy = Literal["none", "concat", "rewrite"]


@dataclass(frozen=True)
class ConversationTurn:
    """One prior turn supplied by the client; context only, never instructions."""

    role: Literal["user", "assistant"]
    content: str


@dataclass(frozen=True)
class AnswerQuery:
    """Validated question plus bounded, non-persisted conversation history."""

    question: str
    history: tuple[ConversationTurn, ...] = ()


class CitationReference(BaseModel):
    """Accept only a chunk identifier and a quote from the untrusted candidate."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    chunk_id: str
    quote: str


class AnswerCandidate(BaseModel):
    """Describe the untrusted JSON envelope; cross-field rules run in the service."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    # "out_of_scope": the model signals a question unrelated to the corpus
    # (contract v1.1 reason ``out_of_scope``); same empty shape as "abstained".
    status: Literal["answered", "abstained", "out_of_scope"]
    answer: str | None
    citations: list[CitationReference]


# Strict JSON Schema mirroring AnswerCandidate for provider structured outputs.
ANSWER_CANDIDATE_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {
        "status": {
            "type": "string",
            "enum": ["answered", "abstained", "out_of_scope"],
        },
        "answer": {"type": ["string", "null"]},
        "citations": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "chunk_id": {"type": "string"},
                    "quote": {"type": "string"},
                },
                "required": ["chunk_id", "quote"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["status", "answer", "citations"],
    "additionalProperties": False,
}


class StandaloneQuestion(BaseModel):
    """Describe the untrusted rewrite envelope: exactly one question string."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    question: str


# Strict JSON Schema mirroring StandaloneQuestion for provider structured outputs.
STANDALONE_QUESTION_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {"question": {"type": "string"}},
    "required": ["question"],
    "additionalProperties": False,
}


@dataclass(frozen=True)
class AnswerCitation:
    """Carry catalog-attested provenance and a quote verified against the chunk."""

    chunk_id: str
    document_id: str
    document_title: str
    version_id: str
    version_label: str | None
    section: str | None
    page_start: int
    page_end: int
    quote: str


@dataclass(frozen=True)
class AnswerDiagnostics:
    """Per-request phase timings, token totals and the retrieval question.

    Content-free except ``retrieval_question`` (set only when it differs from
    the student's question and the request had no history, i.e. a standalone
    rewrite; history-derived text is never set); the HTTP layer exposes these
    as response headers (``Server-Timing``, ``X-Usage-Total-Tokens``,
    ``X-Retrieval-Question``), never in the JSON body. ``None`` means the
    phase did not run or the provider did not report the count.
    """

    rewrite_ms: float | None = None
    retrieval_ms: float | None = None
    generation_ms: float | None = None
    validation_ms: float | None = None
    total_tokens: int | None = None
    retrieval_question: str | None = None


@dataclass(frozen=True)
class AnswerResult:
    """Report structural/provenance validation, NOT semantic support for every claim.

    Usage is provider-reported metadata, never a monetary cost guarantee.
    generation_attempted means consumption is possible, not confirmed.
    """

    status: Literal["answered", "abstained", "unavailable"]
    answer: str | None = None
    reason: AbstentionReason | None = None
    citations: tuple[AnswerCitation, ...] = ()
    referral: str | None = None
    generation_attempted: bool = False
    usage: TokenUsage | None = None
    # Observability side channel; excluded from equality (not part of the result).
    diagnostics: AnswerDiagnostics | None = field(default=None, compare=False)
