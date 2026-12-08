"""Minimal JSON-over-HTTP client on the standard library (``urllib``)."""

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

MAX_RETRIES = 3
MAX_RETRY_WAIT = 65.0


def _parse_retry_after(value: str | None) -> float | None:
    """Parse a ``Retry-After`` header expressed in seconds (dates are ignored)."""
    try:
        seconds = float(value) if value is not None else None
    except ValueError:
        return None
    return seconds if seconds is not None and seconds >= 0 else None


@dataclass(frozen=True)
class HttpResult:
    """Outcome of one POST: status (``None`` on transport error) and timing."""

    status: int | None
    body: dict | None
    latency_ms: float
    error: str | None = None
    retry_after: float | None = None


class JsonClient:
    """POST JSON to ``base_url + path`` and measure client-side latency.

    Redirects are not followed blindly: ``urllib`` follows them by default, so
    the opener installs a handler that refuses them (an evaluation should hit
    exactly the declared endpoint).
    """

    def __init__(
        self,
        base_url: str,
        timeout: float = 60.0,
        delay: float = 0.0,
        max_retries: int = MAX_RETRIES,
    ) -> None:
        """Store the base URL, per-request timeout and rate-limit settings.

        ``delay`` seconds are waited between consecutive requests; an HTTP 429
        is retried up to ``max_retries`` times honouring ``Retry-After``.
        """
        if not base_url.startswith(("http://", "https://")):
            raise ValueError("base_url debe empezar por http:// o https://")
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.delay = max(0.0, delay)
        self.max_retries = max_retries
        self._last_request: float | None = None
        self._opener = urllib.request.build_opener(_NoRedirect())

    def post(self, path: str, payload: dict) -> HttpResult:
        """Send one request with pacing and bounded 429 retries; never raises."""
        result = self._paced_post(path, payload)
        for _ in range(self.max_retries):
            if result.status != 429:
                break
            time.sleep(min(result.retry_after or self.delay or 1.0, MAX_RETRY_WAIT))
            result = self._paced_post(path, payload)
        return result

    def _paced_post(self, path: str, payload: dict) -> HttpResult:
        if self._last_request is not None:
            wait = self.delay - (time.monotonic() - self._last_request)
            if wait > 0:
                time.sleep(wait)
        try:
            return self._post_once(path, payload)
        finally:
            self._last_request = time.monotonic()

    def _post_once(self, path: str, payload: dict) -> HttpResult:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "unitropico-eval/0.1",
        }
        if path.rstrip("/").endswith("/chat"):
            # Keep evaluation runs out of production analytics and the FAQ.
            headers["X-Chat-Log"] = "off"
        request = urllib.request.Request(
            self.base_url + path, data=data, method="POST", headers=headers
        )
        started = time.perf_counter()
        retry_after = None
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                raw = response.read()
                status = response.status
        except urllib.error.HTTPError as error:
            raw = error.read()
            status = error.code
            retry_after = _parse_retry_after(error.headers.get("Retry-After"))
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            elapsed = (time.perf_counter() - started) * 1000
            return HttpResult(None, None, elapsed, f"{type(error).__name__}: {error}")
        elapsed = (time.perf_counter() - started) * 1000
        try:
            body = json.loads(raw) if raw else None
        except json.JSONDecodeError, UnicodeDecodeError:
            return HttpResult(status, None, elapsed, "respuesta no JSON", retry_after)
        if body is not None and not isinstance(body, dict):
            return HttpResult(
                status, None, elapsed, "JSON no es un objeto", retry_after
            )
        return HttpResult(status, body, elapsed, None, retry_after)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102
        return None
