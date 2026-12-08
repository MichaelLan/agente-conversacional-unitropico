from collections.abc import Mapping
from typing import ClassVar, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator


class Settings(BaseModel):
    """Validated configuration built from an explicit environment mapping."""

    model_config = ConfigDict(frozen=True)
    ENV_NAMES: ClassVar[dict[str, str]] = {
        "LOG_LEVEL": "log_level",
        "EXPOSE_DOCS": "expose_docs",
        "RAG_BASE_URL": "rag_base_url",
        "RAG_RETRIEVAL_TIMEOUT_SECONDS": "rag_retrieval_timeout_seconds",
        "RAG_ANSWER_TIMEOUT_SECONDS": "rag_answer_timeout_seconds",
        "ADMIN_TOKEN": "admin_token",
        "ADMIN_MAX_UPLOAD_BYTES": "admin_max_upload_bytes",
        "RATE_LIMIT_SALT": "rate_limit_salt",
        "RATE_LIMIT_REQUIRED": "rate_limit_required",
        "INTERACTION_LOG_ENABLED": "interaction_log_enabled",
        "RETENTION_DAYS": "retention_days",
        "FAQ_WINDOW_DAYS": "faq_window_days",
        "FAQ_MIN_COUNT": "faq_min_count",
        "FAQ_MIN_CLIENTS": "faq_min_clients",
        "FAQ_MIN_ANSWERED_RATE": "faq_min_answered_rate",
        "FAQ_MIN_PUBLIC": "faq_min_public",
        "FAQ_MAX_PUBLIC": "faq_max_public",
        "FAQ_MAX_GROUPS": "faq_max_groups",
        # Alias accepted for the orchestrator's name; FAQ_PUBLISH_MODE wins.
        "FAQ_PUBLICATION_MODE": "faq_publish_mode",
        "FAQ_PUBLISH_MODE": "faq_publish_mode",
        "PRIVACY_CONTROLLER": "privacy_controller",
        "PRIVACY_CONTACT_EMAIL": "privacy_contact_email",
        "PRIVACY_POLICY_URL": "privacy_policy_url",
    }

    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    expose_docs: bool = False
    rag_base_url: str = Field(default="https://rag.internal", min_length=1)
    rag_retrieval_timeout_seconds: float = Field(default=10, gt=0, le=120)
    rag_answer_timeout_seconds: float = Field(default=45, gt=0, le=120)
    # Wrangler secret; absent or empty keeps every /admin route closed (503).
    admin_token: SecretStr | None = None
    # Ingestion rejects PDFs above 50 MB, so a larger upload could never be processed.
    admin_max_upload_bytes: int = Field(default=25 * 1024 * 1024, gt=0, le=50_000_000)

    # Optional secret salting the hashed client key; absent/empty uses a default.
    rate_limit_salt: SecretStr | None = None
    # True: a missing or failing rate limiter answers 503 instead of letting through.
    rate_limit_required: bool = False

    # Usage log (chat_interactions) kill switch; false: no row, no X-Interaction-Id.
    interaction_log_enabled: bool = True
    # Interactions and their feedback are purged after this many days.
    retention_days: int = Field(default=180, ge=30, le=365)
    faq_window_days: int = Field(default=90, ge=7, le=365)
    faq_min_count: int = Field(default=3, ge=1, le=1000)
    faq_min_clients: int = Field(default=3, ge=1, le=1000)
    faq_min_answered_rate: float = Field(default=0.6, ge=0, le=1)
    faq_min_public: int = Field(default=6, ge=0, le=50)
    faq_max_public: int = Field(default=12, ge=1, le=50)
    faq_max_groups: int = Field(default=300, ge=10, le=1000)
    # auto: eligible usage groups are published unless PII or blocklist; review:
    # they wait as candidates for an admin.
    faq_publish_mode: Literal["auto", "review"] = "auto"
    privacy_controller: str = Field(
        default="Unitrópico – Bienestar Universitario", min_length=1, max_length=200
    )
    # Empty means "not defined yet": GET /faq returns null.
    privacy_contact_email: str = Field(default="", max_length=254)
    privacy_policy_url: str = Field(default="", max_length=500)

    @model_validator(mode="after")
    def check_coherence(self) -> Self:
        """FAQ bounds must be ordered and the policy URL must be https."""
        if self.faq_min_public > self.faq_max_public:
            raise ValueError("faq_min_public must not exceed faq_max_public")
        url = self.privacy_policy_url.strip()
        if url and not url.startswith("https://"):
            raise ValueError("privacy_policy_url must start with https://")
        email = self.privacy_contact_email.strip()
        if email and ("@" not in email or " " in email):
            raise ValueError("privacy_contact_email must be an email address")
        return self

    @classmethod
    def from_mapping(cls, env: Mapping[str, object]) -> Self:
        """Read only the known variable names; absent ones keep their defaults."""
        values = {
            field: env[name] for name, field in cls.ENV_NAMES.items() if name in env
        }
        return cls.model_validate(values)
