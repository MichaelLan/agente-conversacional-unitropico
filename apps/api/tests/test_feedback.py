import pytest
from admin_fakes import FakeD1, call
from usage_support import add_interaction, usage_app

from unitropico_api.api.rate_limit import early_public_body_rejection
from unitropico_api.core.settings import Settings

ID = "0123456789abcdef0123456789abcdef"


def feedback(app, body):
    """POST /feedback."""
    return call(app, "POST", "/feedback", body=body)


def ratings(db):
    """Stored feedback rows."""
    return db.sql("SELECT interaction_id, rating, reason FROM chat_feedback")


def test_feedback_upserts_last_write_wins():
    """204 without body; re-rating overwrites rating and reason."""
    db = FakeD1()
    app = usage_app(db)
    interaction = add_interaction(db)
    assert feedback(
        app, {"interaction_id": interaction, "rating": -1, "reason": "outdated"}
    )[::2] == (204, None)
    assert ratings(db) == [
        {"interaction_id": interaction, "rating": -1, "reason": "outdated"}
    ]
    assert feedback(app, {"interaction_id": interaction, "rating": 1})[0] == 204
    assert ratings(db) == [{"interaction_id": interaction, "rating": 1, "reason": None}]


def test_unknown_id_is_also_204():
    """No existence oracle: orphans are stored and purged later."""
    db = FakeD1()
    assert feedback(usage_app(db), {"interaction_id": ID, "rating": 1})[0] == 204
    assert len(ratings(db)) == 1


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"interaction_id": ID},
        {"interaction_id": ID, "rating": 0},
        {"interaction_id": ID, "rating": 2},
        {"interaction_id": ID, "rating": True},
        {"interaction_id": ID, "rating": "1"},
        {"interaction_id": ID, "rating": 1, "reason": "outdated"},
        {"interaction_id": ID, "rating": -1, "reason": "spam"},
        {"interaction_id": ID.upper(), "rating": 1},
        {"interaction_id": "x" * 32, "rating": 1},
        {"interaction_id": ID, "rating": 1, "comment": "texto libre"},
    ],
)
def test_invalid_feedback_is_422(body):
    """Strict body: ints only, reason enum only with -1, no extra keys."""
    db = FakeD1()
    status, _, payload = feedback(usage_app(db), body)
    assert status == 422 and payload["detail"]
    assert ratings(db) == []


def test_storage_failures_are_503():
    """Missing or broken D1: 503 storage_unavailable."""
    status, _, body = feedback(usage_app(None), {"interaction_id": ID, "rating": 1})
    assert (status, body["error"]["code"]) == (503, "storage_unavailable")
    db = FakeD1()
    db.broken = True
    status, _, body = feedback(usage_app(db), {"interaction_id": ID, "rating": 1})
    assert (status, body["error"]["code"]) == (503, "storage_unavailable")


class Quota:
    """Limiter allowing `n` calls."""

    def __init__(self, n):
        """Start the counter."""
        self.n, self.calls = n, 0

    async def allow(self, key):
        """Allow while under quota."""
        self.calls += 1
        return self.calls <= self.n


def test_feedback_is_rate_limited():
    """429 with Retry-After once the feedback quota is exhausted."""
    db = FakeD1()
    app = usage_app(db, feedback_limiter=Quota(1))
    assert feedback(app, {"interaction_id": ID, "rating": 1})[0] == 204
    status, headers, body = feedback(app, {"interaction_id": ID, "rating": -1})
    assert (status, headers["retry-after"], body["error"]["code"]) == (
        429,
        "60",
        "rate_limited",
    )
    assert ratings(db)[0]["rating"] == 1


def test_required_limiter_missing_is_503():
    """RATE_LIMIT_REQUIRED without the binding fails closed."""
    app = usage_app(FakeD1(), Settings(rate_limit_required=True))
    status, _, body = feedback(app, {"interaction_id": ID, "rating": 1})
    assert (status, body["error"]["code"]) == (503, "rate_limit_unavailable")


def test_feedback_body_limit_is_one_kib():
    """Early rejection: 413 above 1 KiB, 411 chunked, chat keeps 64 KiB."""

    def headers(**values):
        """Header getter."""
        return lambda name: values.get(name.replace("-", "_"))

    over = early_public_body_rejection(
        "POST", "/feedback", headers(content_length="1025")
    )
    assert over[0] == 413 and "1024" in over[2]["error"]["message"]
    assert (
        early_public_body_rejection("POST", "/feedback", headers(content_length="1024"))
        is None
    )
    chunked = early_public_body_rejection(
        "POST", "//feedback", headers(transfer_encoding="chunked")
    )
    assert chunked[0] == 411
    assert (
        early_public_body_rejection("POST", "/chat", headers(content_length="5000"))
        is None
    )
