import asyncio
import re
from collections.abc import Awaitable, Callable, MutableMapping
from contextvars import ContextVar
from typing import Any, Protocol
from urllib.parse import unquote

from pydantic import BaseModel

from unitropico_api.domain.chat import MAX_REFERRAL_LENGTH, ChatRequest
from unitropico_api.domain.errors import MalformedUpstream, UpstreamUnavailable
from unitropico_api.domain.interactions import RagExtras
from unitropico_api.domain.retrieval import RetrievalQuery

HEALTH_TIMEOUT_SECONDS = 3
_TIMING = re.compile(r"^\s*([A-Za-z0-9_-]+)\s*(?:;.*?\bdur=([0-9]+(?:\.[0-9]+)?))?")
_MAX_HEADER_INT = 10**9


class BindingResponse(Protocol):
    """Subset of a Workers fetch response used by the client."""

    status: int

    async def json(self) -> object:
        """Decode the response body as JSON."""
        ...


class ServiceBinding(Protocol):
    """Subset of a Workers service binding used by the client."""

    async def fetch(
        self,
        url: str,
        *,
        method: str,
        headers: dict[str, str],
        body: str | None = None,
    ) -> BindingResponse:
        """Send one HTTP request to the bound service."""
        ...


class RagServiceBindingClient:
    """Send retrieval and answer requests through a native service binding."""

    def __init__(
        self,
        binding: ServiceBinding,
        *,
        base_url: str = "https://rag.internal",
        retrieval_timeout: float = 10,
        answer_timeout: float = 45,
    ) -> None:
        """Receive the binding and transport limits; never settings or env."""
        self._binding = binding
        self._base_url = base_url.rstrip("/")
        self._retrieval_timeout = retrieval_timeout
        self._answer_timeout = answer_timeout

    async def query(self, request: RetrievalQuery) -> object:
        """Return decoded retrieval JSON; schema validation is the caller's."""
        return (
            await self._post(
                "/retrieval/query",
                request,
                self._retrieval_timeout,
                read_referral=False,
            )
        )[1]

    async def answer(self, request: ChatRequest) -> object:
        """Return decoded answer JSON; the timeout covers retrieval plus LLM."""
        return (await self.answer_with_extras(request))[0]

    async def answer_with_extras(
        self, request: ChatRequest
    ) -> tuple[object, RagExtras]:
        """Return decoded answer JSON plus the optional RAG metadata headers."""
        response, payload = await self._post(
            "/answer", request, self._answer_timeout, read_referral=True
        )
        return payload, parse_rag_extras(response)

    async def health(self) -> bool:
        """GET the RAG /health through the binding; True only on 2xx."""
        try:
            async with asyncio.timeout(HEALTH_TIMEOUT_SECONDS):
                response = await self._binding.fetch(
                    self._base_url + "/health", method="GET", headers={}
                )
        except Exception:  # JS exceptions have no common base.
            return False
        status = response.status
        return (
            isinstance(status, int)
            and not isinstance(status, bool)
            and (200 <= status < 300)
        )

    async def _post(
        self, path: str, request: BaseModel, timeout: float, *, read_referral: bool
    ) -> tuple[BindingResponse, object]:
        """Post JSON and map transport failures to UpstreamUnavailable.

        Returns the raw response (for headers) and its decoded JSON.
        """
        try:
            async with asyncio.timeout(timeout):
                try:
                    response = await self._binding.fetch(
                        self._base_url + path,
                        method="POST",
                        headers={"Content-Type": "application/json"},
                        body=request.model_dump_json(),
                    )
                except Exception as error:  # JS exceptions have no common base.
                    raise UpstreamUnavailable(type(error).__name__) from None
                status = response.status
                if isinstance(status, bool) or not isinstance(status, int):
                    raise UpstreamUnavailable("InvalidStatus")
                if not 200 <= status < 300:
                    referral = None
                    if read_referral and status == 503:
                        referral = await _safe_referral(response)
                    raise UpstreamUnavailable(f"http_{status}", referral)
                try:
                    return response, await response.json()
                except ValueError:
                    raise MalformedUpstream() from None
        except TimeoutError:
            raise UpstreamUnavailable("TimeoutError") from None


def _header(response: object, name: str) -> str | None:
    """Read one response header, tolerating doubles without headers."""
    headers = getattr(response, "headers", None)
    getter = getattr(headers, "get", None)
    if getter is None:
        return None
    try:
        value = getter(name)
    except Exception:  # Header access is best-effort metadata.
        return None
    return value if isinstance(value, str) else None


def _milliseconds(value: str | None) -> int | None:
    """Parse a non-negative duration or count; None when absent or invalid."""
    if value is None:
        return None
    try:
        number = round(float(value))
    except ValueError:
        return None
    return number if 0 <= number < _MAX_HEADER_INT else None


def parse_rag_extras(response: object) -> RagExtras:
    """Read the optional WP-R1 headers of a RAG answer.

    ``Server-Timing: rewrite;dur=12, retrieval;dur=340, generation;dur=2100``,
    ``X-Usage-Total-Tokens: 5321`` and ``X-Retrieval-Question`` (percent-encoded
    UTF-8, at most 500 characters). Anything malformed is ignored.
    """
    timings: dict[str, int | None] = {}
    for part in (_header(response, "server-timing") or "").split(","):
        match = _TIMING.match(part)
        if match and match.group(2) is not None:
            timings[match.group(1).lower()] = _milliseconds(match.group(2))
    tokens = (_header(response, "x-usage-total-tokens") or "").strip()
    question = _header(response, "x-retrieval-question")
    if question is not None:
        try:
            question = unquote(question, errors="strict").strip()[:500] or None
        except UnicodeDecodeError:
            question = None
    return RagExtras(
        retrieval_question=question,
        retrieval_ms=timings.get("retrieval"),
        generation_ms=timings.get("generation"),
        total_tokens=_milliseconds(tokens) if tokens.isdigit() else None,
    )


async def _safe_referral(response: BindingResponse) -> str | None:
    """Extract a plausible referral from an unavailable body, else None."""
    try:
        body = await response.json()
    except Exception:  # Body is optional diagnostics only.
        return None
    if isinstance(body, dict):
        referral = body.get("referral")
        if (
            isinstance(referral, str)
            and referral.strip()
            and len(referral) <= MAX_REFERRAL_LENGTH
        ):
            return referral
    return None


_current_env: ContextVar[object | None] = ContextVar("rag_env", default=None)


def request_binding(name: str) -> object | None:
    """Return a binding of the current request's env, or None if absent."""
    return getattr(_current_env.get(), name, None)


class RequestScopedRagClient:
    """Resolve the RAG binding lazily from the environment of the current request."""

    def __init__(
        self,
        *,
        binding_name: str = "RAG",
        base_url: str,
        retrieval_timeout: float,
        answer_timeout: float,
    ) -> None:
        """Keep transport limits; the binding itself is looked up per call."""
        self._binding_name = binding_name
        self._limits = {
            "base_url": base_url,
            "retrieval_timeout": retrieval_timeout,
            "answer_timeout": answer_timeout,
        }

    def _client(self) -> RagServiceBindingClient:
        """Build a client around the current request's binding or fail closed."""
        binding = request_binding(self._binding_name)
        if binding is None:
            raise UpstreamUnavailable("BindingMissing")
        return RagServiceBindingClient(binding, **self._limits)

    async def query(self, request: RetrievalQuery) -> object:
        """Delegate retrieval to the request's binding."""
        return await self._client().query(request)

    async def answer(self, request: ChatRequest) -> object:
        """Delegate answering to the request's binding."""
        return await self._client().answer(request)

    async def answer_with_extras(
        self, request: ChatRequest
    ) -> tuple[object, RagExtras]:
        """Delegate answering and keep the RAG metadata headers."""
        return await self._client().answer_with_extras(request)

    async def health(self) -> bool:
        """Probe the RAG /health; False when the binding is missing."""
        if request_binding(self._binding_name) is None:
            return False
        return await self._client().health()


Scope = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Any]]
Send = Callable[[Any], Awaitable[None]]


class RequestEnvMiddleware:
    """ASGI middleware exposing `scope["env"]` to request-scoped adapters."""

    def __init__(self, app: Callable[[Scope, Receive, Send], Awaitable[None]]) -> None:
        """Wrap the composed ASGI application."""
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Bind the request env for the duration of the call."""
        token = _current_env.set(scope.get("env"))
        try:
            await self._app(scope, receive, send)
        finally:
            _current_env.reset(token)
