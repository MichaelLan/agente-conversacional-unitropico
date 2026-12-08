import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime

from fastapi import APIRouter, BackgroundTasks, Request, params
from fastapi.responses import JSONResponse

from unitropico_api.domain.chat import MAX_REFERRAL_LENGTH, ChatRequest, ChatResponse
from unitropico_api.domain.errors import MalformedUpstream, UpstreamUnavailable
from unitropico_api.domain.interactions import (
    CHAT_SOURCES,
    InteractionDraft,
    RagExtras,
)
from unitropico_api.services.chat import ChatService
from unitropico_api.services.interactions import InteractionRecorder

DEFAULT_REFERRAL = (
    "No puedo responder en este momento. Por favor, consulta directamente con "
    "Bienestar Universitario."
)
CLIENT_IP_HEADER = "cf-connecting-ip"
SESSION_HEADER = "x-chat-session"
SOURCE_HEADER = "x-chat-source"
LOG_HEADER = "x-chat-log"
INTERACTION_HEADER = "X-Interaction-Id"


def unavailable_body(referral: str | None = None) -> dict[str, str]:
    """Build the unavailable body, using a valid upstream referral if present."""
    valid = (
        referral is not None
        and bool(referral.strip())
        and len(referral) <= MAX_REFERRAL_LENGTH
    )
    return {
        "status": "unavailable",
        "referral": referral if valid else DEFAULT_REFERRAL,
    }


def create_chat_router(
    service: ChatService,
    dependencies: list[params.Depends] | None = None,
    recorder: InteractionRecorder | None = None,
    *,
    clock: Callable[[], float] = time.perf_counter,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> APIRouter:
    """Bind the chat service to the public POST /chat route.

    `dependencies` run before the body reaches the service (rate limiting).
    With an enabled `recorder`, every answered, abstained, 502 and 503 result
    gets an `X-Interaction-Id` and is logged after the response is sent
    (Starlette background task, kept alive by the Workers ASGI bridge).
    """
    router = APIRouter()

    @router.post(
        "/chat",
        response_model=ChatResponse,
        dependencies=dependencies or [],
        responses={
            429: {"description": "Rate limited; error envelope, Retry-After"},
            502: {"description": "Invalid RAG payload"},
            503: {"description": "RAG unavailable; carries a referral"},
        },
    )
    async def chat(
        payload: ChatRequest, request: Request, background: BackgroundTasks
    ) -> JSONResponse:
        """Answer with cited evidence or abstain; never stores the conversation.

        Question is trimmed to 1-500 code points; history has at most 6 messages.
        Returns 503 when RAG is missing or failing and 502 on an invalid payload.
        Optional headers: X-Chat-Session (UUID v4), X-Chat-Source
        (typed|faq|suggestion|retry), X-Chat-Log: off (store metrics only).
        """
        started = clock()
        extras = RagExtras()
        result: ChatResponse | None = None
        try:
            result, extras = await service.answer_with_extras(payload)
            response = JSONResponse(result.model_dump(mode="json"))
            status, reason = result.status, result.reason
        except UpstreamUnavailable as error:
            response = JSONResponse(unavailable_body(error.referral), status_code=503)
            status, reason = "unavailable", error.reason
        except MalformedUpstream:
            response = JSONResponse(unavailable_body(None), status_code=502)
            status, reason = "upstream_invalid", "malformed"
        if recorder is None or not recorder.enabled:
            return response
        interaction_id = uuid.uuid4().hex
        response.headers[INTERACTION_HEADER] = interaction_id
        headers = request.headers
        source = (headers.get(SOURCE_HEADER) or "typed").strip().lower()
        citations = result.citations if result is not None else []
        draft = InteractionDraft(
            interaction_id=interaction_id,
            created_at=now(),
            question=payload.question,
            history_turns=len(payload.history),
            source=source if source in CHAT_SOURCES else "typed",
            log_mode=(
                "metrics"
                if (headers.get(LOG_HEADER) or "").strip().lower() == "off"
                else "full"
            ),
            status=status,
            reason=reason,
            latency_ms=round((clock() - started) * 1000),
            cited_document_ids=tuple(c.document_id for c in citations),
            cited_chunk_ids=tuple(c.chunk_id for c in citations),
            extras=extras,
            client_ip=headers.get(CLIENT_IP_HEADER),
            session_id=(headers.get(SESSION_HEADER) or "").strip() or None,
        )
        background.add_task(recorder.record, draft)
        return response

    return router
