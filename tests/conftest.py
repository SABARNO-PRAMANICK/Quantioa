"""
Shared pytest fixtures & configuration for Quantioa tests.

Forces in-memory-only mode for auth tests by disabling the DB session factory,
and provides a mock async DB session for endpoints that use Depends(get_db).
"""

import pytest
from unittest.mock import patch, AsyncMock, MagicMock


class _FakeAsyncSession:
    """Lightweight fake AsyncSession for tests that use Depends(get_db).

    Endpoints that actually query the DB will get empty results or None,
    which triggers their graceful fallback paths.
    """

    async def commit(self):
        pass

    async def rollback(self):
        pass

    async def close(self):
        pass

    async def execute(self, *args, **kwargs):
        """Return an empty result set for any query."""
        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = []
        mock_result.scalars.return_value.first.return_value = None
        mock_result.scalar_one_or_none.return_value = None
        mock_result.scalar.return_value = None
        return mock_result

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass


async def _override_get_db():
    """Replacement for get_db that yields a fake async session."""
    session = _FakeAsyncSession()
    yield session


@pytest.fixture(autouse=True)
def disable_db_session():
    """Ensure auth service tests always use in-memory fallback for _get_db_session,
    and get a fake session for Depends(get_db) endpoints.

    Without this, tests can leak state into a running Postgres instance,
    causing flaky failures (e.g., duplicate emails from previous runs).
    """
    import quantioa.services.auth.main as auth_main
    from quantioa.services.auth.main import app
    from quantioa.db.engine import get_db
    app.dependency_overrides[get_db] = _override_get_db
    if hasattr(auth_main, "_get_db_session"):
        with patch("quantioa.services.auth.main._get_db_session", return_value=None):
            yield
    else:
        yield
    app.dependency_overrides.clear()
