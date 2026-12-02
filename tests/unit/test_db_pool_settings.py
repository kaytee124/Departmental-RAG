"""The SQLAlchemy pool is sized from settings instead of library defaults."""

from __future__ import annotations

from app.core.config import Settings, get_settings
from app.db.session import get_engine, reset_db_state


def test_pool_defaults_cover_the_request_thread_pool() -> None:
    settings = Settings()
    # uvicorn/anyio give each worker 40 request threads; a pool that cannot serve
    # them queues threads inside checkout and starves the ones holding connections.
    assert settings.db_pool_size + settings.db_max_overflow >= 30
    assert settings.db_pool_timeout <= 10


def test_engine_pool_is_sized_from_settings(monkeypatch) -> None:
    monkeypatch.setenv("DB_POOL_SIZE", "3")
    monkeypatch.setenv("DB_MAX_OVERFLOW", "4")
    monkeypatch.setenv("DB_POOL_TIMEOUT", "2.5")
    get_settings.cache_clear()
    reset_db_state()
    try:
        pool = get_engine().pool
        assert pool.size() == 3
        assert pool._max_overflow == 4
        assert pool.timeout() == 2.5
    finally:
        reset_db_state()
        get_settings.cache_clear()
