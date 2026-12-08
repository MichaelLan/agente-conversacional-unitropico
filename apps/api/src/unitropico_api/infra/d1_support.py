"""Shared plumbing of the usage adapters (interactions, FAQ, analytics, sources).

Every failure becomes `StorageUnavailable` (503): these tables are written
only by the API with validated values, so a constraint failure is a bug, not
user input. Errors are logged by type only, never with SQL or values.
"""

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from unitropico_api.core.logger import get_logger
from unitropico_api.domain.admin import AdminError, StorageUnavailable
from unitropico_api.infra.d1 import D1Database, D1Statement

_log = get_logger()
UNAVAILABLE_MESSAGE = "El almacenamiento no está disponible en este momento."


def rows(result: object) -> list[dict[str, Any]]:
    """Extract rows from a D1 result (mapping or attribute style)."""
    found = result.get("results") if isinstance(result, Mapping) else None
    if found is None:
        found = getattr(result, "results", None) or []
    return [dict(row) for row in found]


class D1Access:
    """Run statements on a D1 binding resolved at call time."""

    def __init__(self, database: Callable[[], D1Database | None]) -> None:
        """Receive a provider of the current D1 binding (request or cron env)."""
        self._database = database

    def _db(self) -> D1Database:
        """Return the binding or fail closed."""
        db = self._database()
        if db is None:
            raise StorageUnavailable("storage_unavailable", UNAVAILABLE_MESSAGE)
        return db

    def stmt(self, sql: str, *values: object) -> D1Statement:
        """Prepare and bind one statement."""
        statement = self._db().prepare(sql)
        return statement.bind(*values) if values else statement

    async def all(self, sql: str, *values: object) -> list[dict[str, Any]]:
        """Run a query and return its rows."""
        try:
            return rows(await self.stmt(sql, *values).all())
        except AdminError:
            raise
        except Exception as error:  # JS exceptions have no common base.
            raise _unavailable(error) from None

    async def first(self, sql: str, *values: object) -> dict[str, Any] | None:
        """Run a query and return its first row or None."""
        found = await self.all(sql, *values)
        return found[0] if found else None

    async def batch(
        self, statements: Sequence[D1Statement]
    ) -> list[list[dict[str, Any]]]:
        """Run statements atomically and return the rows of each."""
        if not statements:
            return []
        try:
            results = await self._db().batch(list(statements))
        except AdminError:
            raise
        except Exception as error:  # JS exceptions have no common base.
            raise _unavailable(error) from None
        return [rows(result) for result in results]


def _unavailable(error: Exception) -> StorageUnavailable:
    """Log the failure type and return the 503 domain error."""
    _log.warning("d1 usage failure type=%s", type(error).__name__)
    return StorageUnavailable("storage_unavailable", UNAVAILABLE_MESSAGE)
