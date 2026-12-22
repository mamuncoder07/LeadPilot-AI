"""Pytest fixtures providing isolated temporary SQLite databases and test clients."""

from collections.abc import Callable, Generator
from pathlib import Path

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.orm import Session, sessionmaker

from app.agents.llm_client import MockLLMClient
from app.config import Settings
from app.database import Base, create_db_engine, get_db, init_db
from app.main import app, get_llm_client, get_runtime_settings


@pytest.fixture()
def db_session(tmp_path: Path) -> Generator[Session, None, None]:
    """Create a fresh temporary SQLite database and session for each test."""
    db_file = tmp_path / "test_leadpilot.db"
    engine = create_db_engine(f"sqlite:///{db_file}")
    init_db(bind_engine=engine)
    TestingSessionLocal = sessionmaker(
        bind=engine, autoflush=False, autocommit=False, expire_on_commit=False
    )

    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


@pytest.fixture()
def client(db_session: Session) -> Generator[TestClient, None, None]:
    """Phase 1 capture-only TestClient (auto_process_webhooks=False)."""

    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    def _override_settings() -> Settings:
        return Settings(auto_process_webhooks=False, database_url="sqlite:///:memory:")

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_runtime_settings] = _override_settings
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture()
def workflow_client_factory(
    db_session: Session,
) -> Generator[Callable[[MockLLMClient], TestClient], None, None]:
    """Factory creating a Phase 2 TestClient wired to a given MockLLMClient."""
    active_clients: list[TestClient] = []

    def _make_client(mock_llm: MockLLMClient) -> TestClient:
        def _override_get_db() -> Generator[Session, None, None]:
            yield db_session

        def _override_settings() -> Settings:
            return Settings(auto_process_webhooks=True, database_url="sqlite:///:memory:")

        def _override_llm() -> MockLLMClient:
            return mock_llm

        app.dependency_overrides[get_db] = _override_get_db
        app.dependency_overrides[get_runtime_settings] = _override_settings
        app.dependency_overrides[get_llm_client] = _override_llm
        tc = TestClient(app)
        tc.__enter__()
        active_clients.append(tc)
        return tc

    yield _make_client

    for tc in active_clients:
        tc.__exit__(None, None, None)
    app.dependency_overrides.clear()
