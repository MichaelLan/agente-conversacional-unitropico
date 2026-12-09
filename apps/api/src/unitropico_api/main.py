import os

from fastapi import FastAPI

from unitropico_api.api.admin import create_admin_router, install_admin_error_handlers
from unitropico_api.api.chat import create_chat_router, unavailable_body
from unitropico_api.api.evaluation import create_eval_router
from unitropico_api.api.faq import create_faq_router
from unitropico_api.api.feedback import create_feedback_router
from unitropico_api.api.health import router
from unitropico_api.api.insights import RagProbe, create_insights_router
from unitropico_api.api.rate_limit import (
    error_body,
    install_public_rejection_handler,
    rate_limit,
)
from unitropico_api.api.retrieval import create_retrieval_router
from unitropico_api.api.sources import create_sources_router
from unitropico_api.core.logger import configure_logger
from unitropico_api.core.settings import Settings
from unitropico_api.domain.faq import FaqPolicy, PrivacyInfo
from unitropico_api.services.admin import (
    AdminService,
    BlobStore,
    DocumentRepository,
    IngestionLauncher,
)
from unitropico_api.services.analytics import AnalyticsRepository, AnalyticsService
from unitropico_api.services.chat import AnswerClient, ChatService
from unitropico_api.services.evaluation import EvalRepository, EvalService
from unitropico_api.services.faq import FaqRepository, FaqService
from unitropico_api.services.interactions import (
    FeedbackService,
    InteractionRecorder,
    InteractionRepository,
)
from unitropico_api.services.maintenance import (
    MaintenanceRepository,
    MaintenanceService,
)
from unitropico_api.services.rate_limit import RateLimiter, RateLimitGuard
from unitropico_api.services.retrieval import AsyncRagClient, QueryCoordinationService
from unitropico_api.services.sources import SourceRepository, SourceService

FEEDBACK_UNAVAILABLE = error_body(
    "rate_limit_unavailable", "El servicio no está disponible en este momento."
)


def faq_policy(settings: Settings) -> FaqPolicy:
    """FAQ and retention policy values from settings."""
    return FaqPolicy(
        window_days=settings.faq_window_days,
        min_count=settings.faq_min_count,
        min_clients=settings.faq_min_clients,
        min_answered_rate=settings.faq_min_answered_rate,
        min_public=settings.faq_min_public,
        max_public=settings.faq_max_public,
        max_groups=settings.faq_max_groups,
        publish_mode=settings.faq_publish_mode,
        retention_days=settings.retention_days,
    )


def create_maintenance(
    settings: Settings, repository: MaintenanceRepository | None
) -> MaintenanceService:
    """Maintenance job (purge + FAQ recompute); also used by the cron handler."""
    return MaintenanceService(repository, faq_policy(settings))


def create_app(
    *,
    settings: Settings | None = None,
    rag_client: AsyncRagClient | None = None,
    chat_client: AnswerClient | None = None,
    documents: DocumentRepository | None = None,
    blobs: BlobStore | None = None,
    ingestion: IngestionLauncher | None = None,
    chat_limiter: RateLimiter | None = None,
    retrieval_limiter: RateLimiter | None = None,
    feedback_limiter: RateLimiter | None = None,
    interactions: InteractionRepository | None = None,
    faq_repo: (FaqRepository | MaintenanceRepository) | None = None,
    analytics_repo: AnalyticsRepository | None = None,
    sources_repo: SourceRepository | None = None,
    rag_probe: RagProbe | None = None,
    eval_repo: EvalRepository | None = None,
) -> FastAPI:
    """Compose logging, HTTP app and routes; settings default to os.environ.

    Without limiters (and RATE_LIMIT_REQUIRED unset) public routes are not
    rate limited; with RATE_LIMIT_REQUIRED a missing limiter answers 503.
    Without `interactions` nothing is logged and /feedback answers 503; the
    FAQ, analytics, sources and /admin/eval routes answer 503 without their
    repositories.
    `faq_repo` serves both the FAQ service and the maintenance job.
    """
    settings = settings or Settings.from_mapping(os.environ)
    configure_logger(settings.log_level)
    docs = settings.expose_docs
    app = FastAPI(
        title="API Unitrópico",
        docs_url="/docs" if docs else None,
        redoc_url="/redoc" if docs else None,
        openapi_url="/openapi.json" if docs else None,
    )
    app.include_router(router)
    salt = (
        settings.rate_limit_salt.get_secret_value() if settings.rate_limit_salt else ""
    )
    required = settings.rate_limit_required

    def limits(limiter: RateLimiter | None, route: str, unavailable):
        """Route dependencies for one limiter; none when limiting is off."""
        if limiter is None and not required:
            return []
        guard = RateLimitGuard(limiter, route=route, salt=salt, required=required)
        return [rate_limit(guard, unavailable)]

    retrieval_limits = limits(
        retrieval_limiter,
        "retrieval",
        lambda: {"status": "unavailable", "evidence": []},
    )
    app.include_router(
        create_retrieval_router(QueryCoordinationService(rag_client), retrieval_limits)
    )
    chat_limits = limits(chat_limiter, "chat", unavailable_body)
    recorder = None
    if interactions is not None:
        recorder = InteractionRecorder(
            interactions, salt=salt, enabled=settings.interaction_log_enabled
        )
    app.include_router(
        create_chat_router(ChatService(chat_client), chat_limits, recorder)
    )
    feedback_limits = limits(feedback_limiter, "feedback", lambda: FEEDBACK_UNAVAILABLE)
    app.include_router(
        create_feedback_router(FeedbackService(interactions), feedback_limits)
    )
    policy = faq_policy(settings)
    privacy = PrivacyInfo(
        controller=settings.privacy_controller.strip(),
        contact_email=settings.privacy_contact_email.strip() or None,
        policy_url=settings.privacy_policy_url.strip() or None,
        retention_days=settings.retention_days,
    )
    faq = FaqService(faq_repo, policy, privacy)
    app.include_router(create_faq_router(faq))
    app.include_router(create_sources_router(SourceService(sources_repo)))
    install_public_rejection_handler(app)
    admin = AdminService(
        documents,
        blobs,
        ingestion,
        max_upload_bytes=settings.admin_max_upload_bytes,
    )
    token = settings.admin_token.get_secret_value() if settings.admin_token else None
    app.include_router(create_admin_router(admin, token or None))
    app.include_router(
        create_insights_router(
            faq,
            AnalyticsService(analytics_repo),
            create_maintenance(settings, faq_repo),
            token or None,
            rag_probe,
        )
    )
    app.include_router(create_eval_router(EvalService(eval_repo), token or None))
    install_admin_error_handlers(app)
    return app
