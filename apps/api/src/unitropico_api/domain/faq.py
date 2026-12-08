"""FAQ entities, category catalog and publication policy (no I/O)."""

from dataclasses import dataclass
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

CategoryId = Literal[
    "apoyos",
    "convocatorias",
    "requisitos",
    "renta_joven",
    "bienestar",
    "tramites",
    "becas",
    "otros",
]
# Catalog order is the public display order.
CATEGORIES: tuple[tuple[str, str], ...] = (
    ("apoyos", "Apoyos socioeconómicos"),
    ("convocatorias", "Convocatorias"),
    ("requisitos", "Requisitos"),
    ("renta_joven", "Renta Joven"),
    ("bienestar", "Bienestar Universitario"),
    ("tramites", "Trámites"),
    ("becas", "Becas"),
    ("otros", "Otras preguntas"),
)
CATEGORY_LABELS = dict(CATEGORIES)
FaqStatus = Literal["candidate", "approved", "hidden"]
PublishMode = Literal["auto", "review"]
SUGGESTION_COUNT = 4


@dataclass(frozen=True)
class FaqPolicy:
    """Thresholds of FAQ generation and of the public list."""

    window_days: int = 90
    min_count: int = 3
    min_clients: int = 3
    min_answered_rate: float = 0.6
    min_public: int = 6
    max_public: int = 12
    max_groups: int = 300
    publish_mode: PublishMode = "auto"
    retention_days: int = 180


@dataclass(frozen=True)
class PrivacyInfo:
    """Data-controller notice shown by the web (GET /faq `privacy`)."""

    controller: str
    contact_email: str | None
    policy_url: str | None
    retention_days: int


def _trim(value: object) -> object:
    """Trim strings without coercing other types."""
    return value.strip() if isinstance(value, str) else value


class FaqCreate(BaseModel):
    """POST /admin/faq body: a manual entry, approved on creation."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    question: str = Field(min_length=3, max_length=200)
    category: CategoryId
    pinned: bool = False
    position: int | None = Field(default=None, ge=0, le=999)

    @field_validator("question", mode="before")
    @classmethod
    def trim_question(cls, value: object) -> object:
        """Trim before enforcing the length."""
        return _trim(value)


class FaqPatch(BaseModel):
    """PATCH /admin/faq/{id} body: any non-empty subset of the editable fields."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    question: str | None = Field(default=None, min_length=3, max_length=200)
    category: CategoryId | None = None
    status: FaqStatus | None = None
    pinned: bool | None = None
    position: int | None = Field(default=None, ge=0, le=999)

    @field_validator("question", mode="before")
    @classmethod
    def trim_question(cls, value: object) -> object:
        """Trim before enforcing the length."""
        return _trim(value)

    @model_validator(mode="after")
    def require_change(self) -> Self:
        """Reject empty patches and explicit nulls on non-nullable fields."""
        if not self.model_fields_set:
            raise ValueError("Indique al menos un campo")
        for name in ("question", "category", "status", "pinned"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} no puede ser null")
        return self


class FaqMerge(BaseModel):
    """POST /admin/faq/{id}/merge body."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    into: str = Field(min_length=1, max_length=64)
