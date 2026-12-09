from urllib.parse import unquote, urlsplit

from workers import Response, WorkerEntrypoint, asgi

from unitropico_api.api.admin import early_upload_rejection
from unitropico_api.api.rate_limit import (
    CLIENT_IP_HEADER,
    admin_auth_throttle,
    early_admin_rejection,
    early_public_body_rejection,
)
from unitropico_api.core.logger import configure_logger, get_logger
from unitropico_api.core.settings import Settings
from unitropico_api.infra.d1 import D1DocumentRepository
from unitropico_api.infra.d1_analytics import D1AnalyticsRepository
from unitropico_api.infra.d1_eval import D1EvalRepository
from unitropico_api.infra.d1_faq import D1FaqRepository
from unitropico_api.infra.d1_interactions import D1InteractionRepository
from unitropico_api.infra.d1_sources import D1SourceRepository
from unitropico_api.infra.d1_support import D1Access
from unitropico_api.infra.r2 import R2BlobStore
from unitropico_api.infra.rate_limit import WorkersRateLimiter
from unitropico_api.infra.service_binding import (
    RequestEnvMiddleware,
    RequestScopedRagClient,
    request_binding,
)
from unitropico_api.infra.workflow import WorkflowIngestionLauncher
from unitropico_api.main import create_app, create_maintenance
from unitropico_api.services.rate_limit import RateLimitGuard

_app = None
_settings = None
_log = get_logger()


def _read_settings(env) -> Settings:
    """Settings from the Worker env vars (never os.environ)."""
    values = {
        name: getattr(env, name)
        for name in Settings.ENV_NAMES
        if getattr(env, name, None) is not None
    }
    return Settings.from_mapping(values)


def _compose(env):
    """Compose once per isolate; bindings are resolved per request."""
    global _settings
    settings = _read_settings(env)
    _settings = settings
    usage = D1Access(lambda: request_binding("DB"))
    client = RequestScopedRagClient(
        base_url=settings.rag_base_url,
        retrieval_timeout=settings.rag_retrieval_timeout_seconds,
        answer_timeout=settings.rag_answer_timeout_seconds,
    )
    app = create_app(
        settings=settings,
        rag_client=client,
        chat_client=client,
        documents=D1DocumentRepository(lambda: request_binding("DB")),
        blobs=R2BlobStore(lambda: request_binding("DOCUMENTS")),
        ingestion=WorkflowIngestionLauncher(lambda: request_binding("INGESTION")),
        chat_limiter=WorkersRateLimiter(lambda: request_binding("CHAT_LIMITER")),
        retrieval_limiter=WorkersRateLimiter(
            lambda: request_binding("RETRIEVAL_LIMITER")
        ),
        feedback_limiter=WorkersRateLimiter(
            lambda: request_binding("FEEDBACK_LIMITER")
        ),
        interactions=D1InteractionRepository(usage),
        faq_repo=D1FaqRepository(usage),
        analytics_repo=D1AnalyticsRepository(usage),
        sources_repo=D1SourceRepository(usage),
        rag_probe=client,
        eval_repo=D1EvalRepository(usage),
    )
    return RequestEnvMiddleware(app)


class Default(WorkerEntrypoint):
    """Bridge Workers requests to the lazily composed ASGI application."""

    async def fetch(self, request):
        """Pass the real environment and execution context to the SDK ASGI bridge."""
        global _app
        if _app is None:
            _app = _compose(self.env)
        # asgi.fetch buffers the whole body before FastAPI runs, so decide on
        # uploads and oversized public bodies from the headers alone.
        token = _settings.admin_token
        path = unquote(urlsplit(request.url).path)
        secret = token.get_secret_value() if token else None
        rejection = (
            early_upload_rejection(
                request.method,
                path,
                request.headers.get,
                secret,
                _settings.admin_max_upload_bytes,
            )
            or early_admin_rejection(request.method, path, request.headers.get, secret)
            or early_public_body_rejection(request.method, path, request.headers.get)
        )
        if rejection is not None:
            # Outside the ASGI bridge the request env is not set yet, so read
            # the binding from self.env. Fail-open when it is missing.
            guard = RateLimitGuard(
                WorkersRateLimiter(
                    lambda: getattr(self.env, "ADMIN_AUTH_LIMITER", None)
                ),
                route="admin_auth",
                salt=_settings.rate_limit_salt.get_secret_value()
                if _settings.rate_limit_salt
                else "",
            )
            rejection = await admin_auth_throttle(
                guard, rejection, request.headers.get(CLIENT_IP_HEADER)
            )
        if rejection is not None:
            status, headers, body = rejection
            return Response.from_json(body, status=status, headers=headers)
        return await asgi.fetch(_app, request, self.env, self.ctx)

    async def scheduled(self, controller, *_args):
        """Cron Trigger: retention purge + FAQ recompute; never raises.

        Runs outside the ASGI bridge, so D1 comes from `self.env` directly.
        Extra positional arguments are accepted in case the runtime passes
        (env, ctx) as in the module-level handler style.
        """
        cron = getattr(controller, "cron", None)
        try:
            settings = _settings or _read_settings(self.env)
            configure_logger(settings.log_level)
            database = D1Access(lambda: getattr(self.env, "DB", None))
            service = create_maintenance(settings, D1FaqRepository(database))
            run = await service.run("cron")
            _log.info(
                "scheduled_maintenance cron=%s status=%s", cron, run.get("status")
            )
        except Exception as error:  # A cron failure must only be logged.
            code = getattr(error, "code", None) or type(error).__name__
            _log.warning("scheduled_maintenance_failed cron=%s error=%s", cron, code)
