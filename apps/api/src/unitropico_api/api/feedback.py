from fastapi import APIRouter, Response, params

from unitropico_api.domain.interactions import FeedbackRequest
from unitropico_api.services.interactions import FeedbackService


def create_feedback_router(
    service: FeedbackService, dependencies: list[params.Depends] | None = None
) -> APIRouter:
    """Bind POST /feedback; `dependencies` run first (rate limiting)."""
    router = APIRouter()

    @router.post(
        "/feedback",
        status_code=204,
        dependencies=dependencies or [],
        responses={
            429: {"description": "Rate limited; error envelope, Retry-After"},
            503: {"description": "Storage unavailable; error envelope"},
        },
    )
    async def feedback(payload: FeedbackRequest) -> Response:
        """Store a thumbs up/down for an interaction (last write wins).

        Always 204, also for unknown ids, so it is not an existence oracle.
        `reason` is only accepted with `rating: -1`.
        """
        await service.submit(payload)
        return Response(status_code=204)

    return router
