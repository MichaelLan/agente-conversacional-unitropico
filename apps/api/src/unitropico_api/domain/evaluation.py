"""Evaluation dataset review: request models, item validation and export (no I/O).

`validate_record` ports the checks of evaluations/rag/src/unitropico_eval/
dataset.py (schema in evaluations/rag/datasets/schema.md) so that an imported
or corrected item is rejected here with the same rules the harness applies.
Keep both in sync.
"""

import json
import re
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Decision = Literal["correct", "fix", "discard"]
DECISIONS: tuple[str, ...] = ("correct", "fix", "discard")
ITEM_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$"
_ITEM_ID = re.compile(ITEM_ID_PATTERN)
MAX_ITEMS = 500
MAX_DOCUMENTS = 50
MAX_COMMENT = 2000
MAX_REPORTED_ERRORS = 10

SPLITS = ("dev", "test")
CATEGORIES = ("in_scope", "out_of_scope", "validity", "contradiction", "follow_up")
BEHAVIORS = ("answer", "abstain")
SOURCES = ("draft_from_corpus", "validated_by_staff")
FLAGS = ("blocked_by_missing_ocr", "ocr_defect_on_gold_page", "multi_document")
ABSTAIN_REASONS = (
    "no_evidence",
    "model_abstained",
    "invalid_output",
    "invalid_citation",
    "stale_source",
    "small_talk",
    "out_of_scope",
)
ROLES = ("user", "assistant")
ITEM_KEYS = frozenset(
    {
        "id",
        "split",
        "category",
        "question",
        "history",
        "expected_behavior",
        "gold",
        "reference_answer",
        "source",
        "validated",
        "notes",
        "flags",
        "expected_reason",
    }
)
REQUIRED_KEYS = frozenset(
    {
        "id",
        "split",
        "category",
        "question",
        "expected_behavior",
        "gold",
        "source",
        "validated",
        "notes",
    }
)
GOLD_KEYS = frozenset({"document", "pages", "section", "note"})
SNAPSHOT_STATUSES = ("answered", "abstained", "unavailable")
_TEXT_LIMIT = 20_000


def validate_record(record: object, page_counts: dict[str, int]) -> list[str]:
    """Spanish schema errors of one dataset record (empty list = valid)."""
    if not isinstance(record, dict):
        return ["el ítem no es un objeto JSON"]
    errors: list[str] = []
    rid = record.get("id", "<sin id>")
    extra = set(record) - ITEM_KEYS
    if extra:
        errors.append(f"{rid}: claves no permitidas {sorted(extra)}")
    missing = REQUIRED_KEYS - set(record)
    if missing:
        errors.append(f"{rid}: faltan claves {sorted(missing)}")
        return errors
    if not isinstance(rid, str) or not _ITEM_ID.match(rid):
        errors.append("id vacío, no textual o con caracteres no permitidos")
    if record["split"] not in SPLITS:
        errors.append(f"{rid}: split inválido")
    if record["category"] not in CATEGORIES:
        errors.append(f"{rid}: category inválida")
    if record["expected_behavior"] not in BEHAVIORS:
        errors.append(f"{rid}: expected_behavior inválido")
    if record["source"] not in SOURCES:
        errors.append(f"{rid}: source inválido")
    if not isinstance(record["validated"], bool):
        errors.append(f"{rid}: validated debe ser booleano")
    elif record["source"] == "draft_from_corpus" and record["validated"]:
        errors.append(f"{rid}: un borrador no puede estar validated=true")
    notes = record["notes"]
    if not isinstance(notes, str) or len(notes) > _TEXT_LIMIT:
        errors.append(f"{rid}: notes debe ser texto")
    question = record["question"]
    if not isinstance(question, str) or not 1 <= len(question.strip()) <= 500:
        errors.append(f"{rid}: question debe tener 1..500 caracteres tras strip")
    flags = record.get("flags", [])
    if not isinstance(flags, list) or any(flag not in FLAGS for flag in flags):
        errors.append(f"{rid}: flags inválidos")
        flags = []
    errors.extend(_validate_history(rid, record))
    if "expected_reason" in record and (
        record["expected_reason"] not in ABSTAIN_REASONS
        or record["expected_behavior"] != "abstain"
    ):
        errors.append(f"{rid}: expected_reason inválido o ítem no abstain")
    if "reference_answer" in record and not (
        isinstance(record["reference_answer"], str)
        and record["reference_answer"]
        and len(record["reference_answer"]) <= _TEXT_LIMIT
    ):
        errors.append(f"{rid}: reference_answer debe ser texto no vacío si existe")
    errors.extend(_validate_gold(rid, record, flags, page_counts))
    return errors


def _validate_history(rid: object, record: dict) -> list[str]:
    """History rules: required in follow_up, 1..6 turns of 1..2000 characters."""
    errors: list[str] = []
    history = record.get("history")
    if record["category"] == "follow_up" and not history:
        errors.append(f"{rid}: follow_up requiere history")
    if history is None:
        return errors
    if not isinstance(history, list) or not 1 <= len(history) <= 6:
        return [*errors, f"{rid}: history debe ser lista de 1..6 mensajes"]
    for turn in history:
        if (
            not isinstance(turn, dict)
            or set(turn) != {"role", "content"}
            or turn["role"] not in ROLES
            or not isinstance(turn["content"], str)
            or not 1 <= len(turn["content"].strip()) <= 2000
        ):
            errors.append(f"{rid}: turno de history inválido")
    return errors


def _validate_gold(
    rid: object, record: dict, flags: list, page_counts: dict[str, int]
) -> list[str]:
    """Gold rules: known document, integer pages within 1..page_count."""
    gold = record["gold"]
    if not isinstance(gold, list):
        return [f"{rid}: gold debe ser lista"]
    errors: list[str] = []
    if record["expected_behavior"] == "answer" and not gold:
        errors.append(f"{rid}: un ítem answer requiere evidencia de oro")
    for entry in gold:
        if not isinstance(entry, dict) or not {"document", "pages"} <= set(entry):
            errors.append(f"{rid}: entrada de oro sin document/pages")
            continue
        if set(entry) - GOLD_KEYS:
            errors.append(f"{rid}: claves de oro no permitidas")
        document = entry["document"]
        if not isinstance(document, str) or document not in page_counts:
            errors.append(f"{rid}: documento desconocido")
            continue
        pages = entry["pages"]
        if not isinstance(pages, list) or any(
            not isinstance(page, int) or isinstance(page, bool) for page in pages
        ):
            errors.append(f"{rid}: pages debe ser lista de enteros")
            continue
        if not pages and "blocked_by_missing_ocr" not in flags:
            errors.append(
                f"{rid}: pages vacío solo se admite con blocked_by_missing_ocr"
            )
        if any(not 1 <= page <= page_counts[document] for page in pages):
            errors.append(f"{rid}: página fuera de rango en {document}")
        if entry.get("section") is not None and not isinstance(entry["section"], str):
            errors.append(f"{rid}: section debe ser texto o null")
        if not isinstance(entry.get("note", ""), str):
            errors.append(f"{rid}: note debe ser texto")
    return errors


def summarize_errors(errors: list[str]) -> str:
    """One Spanish message with the first errors and the remaining count."""
    shown = errors[:MAX_REPORTED_ERRORS]
    message = "; ".join(shown)
    if len(errors) > len(shown):
        message += f"; y {len(errors) - len(shown)} errores más"
    return message


def _opt_text(value: object, limit: int = _TEXT_LIMIT) -> str | None:
    """A string (truncated to `limit`) or None for anything else."""
    return value[:limit] if isinstance(value, str) else None


def _opt_int(value: object) -> int | None:
    """An integer that is not a bool, or None."""
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def normalize_snapshot(value: object) -> dict[str, Any] | None:
    """Keep only the known chat snapshot fields; None when not an object."""
    if not isinstance(value, dict):
        return None
    status = value.get("status")
    citations = value.get("citations")
    return {
        "status": status if status in SNAPSHOT_STATUSES else None,
        "reason": _opt_text(value.get("reason"), 100),
        "answer": _opt_text(value.get("answer")),
        "referral": _opt_text(value.get("referral"), 2000),
        "citations": [
            {
                "document": _opt_text(citation.get("document"), 100),
                "document_title": _opt_text(citation.get("document_title"), 300),
                "section": _opt_text(citation.get("section"), 300),
                "page_start": _opt_int(citation.get("page_start")),
                "page_end": _opt_int(citation.get("page_end")),
                "quote": _opt_text(citation.get("quote"), 2000),
            }
            for citation in (citations if isinstance(citations, list) else [])[:32]
            if isinstance(citation, dict)
        ],
        "captured_at": _opt_text(value.get("captured_at"), 40),
        "http": _opt_int(value.get("http")),
    }


def dump_json(value: object) -> str:
    """Compact UTF-8 JSON that keeps key order (stored and exported form)."""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def validated_record(record: dict[str, Any]) -> dict[str, Any]:
    """The record marked as validated by staff, key order preserved."""
    return record | {"source": "validated_by_staff", "validated": True}


def export_record(
    item: dict[str, Any], decision: str | None, edited: dict[str, Any] | None
) -> dict[str, Any] | None:
    """Final record of one item for the export, or None when discarded."""
    if decision == "discard":
        return None
    if decision == "fix" and edited is not None:
        return validated_record(edited)
    if decision == "correct":
        return validated_record(item)
    return item


class EvalDocument(BaseModel):
    """One dataset document: D1 version (for page text) and page count."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    title: str = Field(min_length=1, max_length=300)
    version_id: str | None = Field(default=None, min_length=1, max_length=64)
    page_count: int = Field(ge=1, le=100_000)


class EvalImport(BaseModel):
    """POST /admin/eval/import body; items are checked by `validate_record`."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    items: list[dict[str, Any]] = Field(min_length=1, max_length=MAX_ITEMS)
    documents: dict[str, EvalDocument] = Field(min_length=1, max_length=MAX_DOCUMENTS)
    chat: dict[str, dict[str, Any]] | None = None

    @field_validator("documents")
    @classmethod
    def check_keys(cls, value: dict[str, EvalDocument]) -> dict[str, EvalDocument]:
        """Document keys are short non-empty identifiers."""
        if any(not 1 <= len(key) <= 100 for key in value):
            raise ValueError("Las claves de documents deben tener 1..100 caracteres")
        return value


class ReviewPut(BaseModel):
    """PUT /admin/eval/reviews/{id} body."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    decision: Decision
    edited_item: dict[str, Any] | None = None
    comment: str | None = Field(default=None, max_length=MAX_COMMENT)

    @field_validator("comment", mode="before")
    @classmethod
    def blank_comment(cls, value: object) -> object:
        """Trim the comment; blank becomes None."""
        if isinstance(value, str):
            value = value.strip()
            return value or None
        return value

    @model_validator(mode="after")
    def edited_iff_fix(self) -> Self:
        """`edited_item` is required with fix and forbidden otherwise."""
        if self.decision == "fix" and self.edited_item is None:
            raise ValueError("Corregir requiere edited_item")
        if self.decision != "fix" and self.edited_item is not None:
            raise ValueError("edited_item solo se admite con decision fix")
        return self
