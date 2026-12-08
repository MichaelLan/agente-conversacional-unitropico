"""Usage-log and feedback entities (no I/O)."""

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

InteractionStatus = Literal["answered", "abstained", "unavailable", "upstream_invalid"]
ChatSource = Literal["typed", "faq", "suggestion", "retry"]
LogMode = Literal["full", "metrics"]
FeedbackReason = Literal[
    "incorrect", "incomplete", "not_relevant", "outdated", "unclear", "other"
]
CHAT_SOURCES: frozenset[str] = frozenset({"typed", "faq", "suggestion", "retry"})
INTERACTION_ID = re.compile(r"^[0-9a-f]{32}$")
SESSION_ID = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$",
    re.IGNORECASE,
)
MAX_CITED_IDS = 32
MAX_REASON_LENGTH = 64
MAX_QUESTION_LENGTH = 500


def iso_timestamp(moment: datetime) -> str:
    """Timestamp in the D1 default format ``YYYY-MM-DDTHH:MM:SS.mmmZ`` (UTC)."""
    moment = moment.astimezone(UTC)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


@dataclass(frozen=True)
class RagExtras:
    """Optional answer metadata the RAG sends in response headers (WP-R1)."""

    retrieval_question: str | None = None
    retrieval_ms: int | None = None
    generation_ms: int | None = None
    total_tokens: int | None = None


@dataclass(frozen=True)
class InteractionDraft:
    """Everything known about one /chat call when its response is built.

    `question` is the raw validated question: the recorder scrubs it and never
    logs it. `client_ip` and `session_id` are hashed by the recorder.
    """

    interaction_id: str
    created_at: datetime
    question: str
    history_turns: int
    source: ChatSource
    log_mode: LogMode
    status: InteractionStatus
    reason: str | None
    latency_ms: int
    cited_document_ids: tuple[str, ...] = ()
    cited_chunk_ids: tuple[str, ...] = ()
    extras: RagExtras = field(default_factory=RagExtras)
    client_ip: str | None = None
    session_id: str | None = None


class FeedbackRequest(BaseModel):
    """Public POST /feedback body: one thumbs up/down per interaction."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    interaction_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    rating: Literal[1, -1]
    reason: FeedbackReason | None = None

    @model_validator(mode="before")
    @classmethod
    def reject_booleans(cls, data: object) -> object:
        """`True`/`False` are not ratings even though they equal 1/0."""
        if isinstance(data, dict) and isinstance(data.get("rating"), bool):
            raise ValueError("rating must be 1 or -1")
        return data

    @model_validator(mode="after")
    def reason_only_when_negative(self) -> Self:
        """A reason explains a thumbs down only."""
        if self.rating == 1 and self.reason is not None:
            raise ValueError("reason is only allowed with rating -1")
        return self
