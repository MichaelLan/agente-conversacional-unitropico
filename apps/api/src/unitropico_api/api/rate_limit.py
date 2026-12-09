import re
from collections.abc import Callable

from fastapi import Depends, FastAPI, Request, params
from fastapi.responses import JSONResponse

from unitropico_api.api.admin import (
    ADMIN_PREFIX,
    Rejection,
    bearer_rejection,
    error_body,
    is_upload_request,
    normalize_path,
)
from unitropico_api.services.rate_limit import RateLimitGuard

CLIENT_IP_HEADER = "cf-connecting-ip"
RETRY_AFTER_SECONDS = 60
RATE_LIMITED_MESSAGE = (
    "Has realizado muchas consultas seguidas. Espera un momento e inténtalo de nuevo."
)
# /chat allows 500 + 6 x 2000 code points (~50 KB of UTF-8 at worst); 64 KiB
# leaves room for JSON overhead while refusing oversized bodies before buffering.
MAX_PUBLIC_BODY_BYTES = 64 * 1024
# A feedback body is ~120 bytes; 1 KiB is generous.
MAX_FEEDBACK_BODY_BYTES = 1024
# Body limit of each public POST route.
PUBLIC_POST_LIMITS = {
    "/chat": MAX_PUBLIC_BODY_BYTES,
    "/retrieval/query": MAX_PUBLIC_BODY_BYTES,
    "/feedback": MAX_FEEDBACK_BODY_BYTES,
}
PUBLIC_POST_PATHS = frozenset(PUBLIC_POST_LIMITS)

Body = dict[str, object]


class PublicRejection(Exception):
    """Short-circuit a public route with a ready status, headers and body."""

    def __init__(self, status: int, body: Body, headers: dict[str, str]) -> None:
        """Keep the response parts."""
        super().__init__(status)
        self.status, self.body, self.headers = status, body, headers


def rate_limit(
    guard: RateLimitGuard, unavailable: Callable[[], Body]
) -> params.Depends:
    """Build a route dependency that consults the guard before the handler runs.

    429 `rate_limited` with `Retry-After` when limited; with a required limiter
    that is unavailable, 503 with the route's own `unavailable` body.
    """

    async def enforce(request: Request) -> None:
        """Key on CF-Connecting-IP (hashed by the guard, never logged)."""
        decision = await guard.check(request.headers.get(CLIENT_IP_HEADER))
        if decision == "limited":
            raise PublicRejection(
                429,
                error_body("rate_limited", RATE_LIMITED_MESSAGE),
                {"Retry-After": str(RETRY_AFTER_SECONDS)},
            )
        if decision == "unavailable":
            raise PublicRejection(503, unavailable(), {})

    return Depends(enforce)


def install_public_rejection_handler(app: FastAPI) -> None:
    """Render PublicRejection as JSON with its headers."""

    async def handler(_: Request, error: Exception) -> JSONResponse:
        """Return the prepared response."""
        assert isinstance(error, PublicRejection)
        return JSONResponse(error.body, status_code=error.status, headers=error.headers)

    app.add_exception_handler(PublicRejection, handler)


def early_public_body_rejection(
    method: str,
    path: str,
    header: Callable[[str], str | None],
    max_bytes: int | None = None,
) -> Rejection | None:
    """Refuse oversized public POST bodies from the headers alone.

    The Workers ASGI bridge buffers the body before FastAPI runs. For POST
    /chat, /retrieval/query and /feedback: 413 when Content-Length exceeds
    `max_bytes` (default: the route's PUBLIC_POST_LIMITS entry, 64 KiB or
    1 KiB for /feedback), 411 when it is missing (or invalid) on a chunked
    body. Returns (status, headers, body) or None to continue.
    """
    normalized = normalize_path(path)
    if method.upper() != "POST" or normalized not in PUBLIC_POST_PATHS:
        return None
    if max_bytes is None:
        max_bytes = PUBLIC_POST_LIMITS[normalized]
    length = (header("content-length") or "").strip()
    if length.isascii() and length.isdigit():
        if int(length) > max_bytes:
            return (
                413,
                {},
                error_body(
                    "payload_too_large",
                    f"La solicitud supera el límite de {max_bytes} bytes.",
                ),
            )
        return None
    chunked = "chunked" in (header("transfer-encoding") or "").lower()
    if length or chunked:
        return (
            411,
            {},
            error_body("length_required", "Se requiere el encabezado Content-Length."),
        )
    return None


ADMIN_BODY_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
MAX_ADMIN_BODY_BYTES = 64 * 1024
# A page override holds up to 20000 code points; JSON-escaped (\uXXXX, 12 bytes
# per astral code point) that is at most ~240 KB plus a 300-character reason.
MAX_PAGE_OVERRIDE_BODY_BYTES = 256 * 1024
_PAGE_OVERRIDES_PATH = re.compile(r"^/admin/versions/[^/]+/page-overrides$")
# The evaluation import carries the whole dataset plus chat snapshots (~100 KB
# for 66 items); 500 items stay well below 1 MiB.
MAX_EVAL_IMPORT_BODY_BYTES = 1024 * 1024
EVAL_IMPORT_PATH = "/admin/eval/import"


def admin_body_limit(method: str, normalized_path: str) -> int:
    """Body limit of an admin request.

    256 KiB for POST page-overrides, 1 MiB for POST /admin/eval/import and
    64 KiB otherwise.
    """
    if method.upper() == "POST" and _PAGE_OVERRIDES_PATH.match(normalized_path):
        return MAX_PAGE_OVERRIDE_BODY_BYTES
    if method.upper() == "POST" and normalized_path == EVAL_IMPORT_PATH:
        return MAX_EVAL_IMPORT_BODY_BYTES
    return MAX_ADMIN_BODY_BYTES


def early_admin_rejection(
    method: str,
    path: str,
    header: Callable[[str], str | None],
    token: str | None,
    max_bytes: int | None = None,
) -> Rejection | None:
    """Authenticate every non-upload /admin/* request before its body is read.

    Order: 503 (no token), 401, then for methods with a body 413 when
    Content-Length exceeds the limit and 411 when it is missing or invalid on
    a chunked body. The limit is `max_bytes` when given, else
    `admin_body_limit` (64 KiB; 256 KiB for POST .../page-overrides; 1 MiB for
    POST /admin/eval/import). Uploads
    have their own check; other paths continue.
    """
    normalized = normalize_path(path)
    if is_upload_request(method, path) or not (
        normalized == ADMIN_PREFIX or normalized.startswith(ADMIN_PREFIX + "/")
    ):
        return None
    rejection = bearer_rejection(header, token)
    if rejection is not None:
        return rejection
    if method.upper() not in ADMIN_BODY_METHODS:
        return None
    if max_bytes is None:
        max_bytes = admin_body_limit(method, normalized)
    length = (header("content-length") or "").strip()
    if length.isascii() and length.isdigit():
        if int(length) > max_bytes:
            return (
                413,
                {},
                error_body(
                    "payload_too_large",
                    f"La solicitud supera el límite de {max_bytes} bytes.",
                ),
            )
        return None
    if length or "chunked" in (header("transfer-encoding") or "").lower():
        return (
            411,
            {},
            error_body("length_required", "Se requiere el encabezado Content-Length."),
        )
    return None


async def admin_auth_throttle(
    guard: RateLimitGuard, rejection: Rejection | None, client_ip: str | None
) -> Rejection | None:
    """Replace a 401 with 429 once the client exceeds its failed-auth quota.

    Only consulted when early authentication failed; fail-open when the
    limiter is unavailable (the guard logs it).
    """
    if rejection is None or rejection[0] != 401:
        return rejection
    if await guard.check(client_ip) == "limited":
        return (
            429,
            {"Retry-After": str(RETRY_AFTER_SECONDS)},
            error_body("rate_limited", RATE_LIMITED_MESSAGE),
        )
    return rejection
