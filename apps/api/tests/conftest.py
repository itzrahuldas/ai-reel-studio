"""Shared fixtures for the tests that use the real API and database."""

import os
import uuid
from collections.abc import Callable

import psycopg2
import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import app


@pytest.fixture(scope="session")
def database_url() -> str:
    """Return the address of a migrated Postgres. Without one, skip the test, except in CI."""
    url = settings.DATABASE_URL.replace("+asyncpg", "")
    try:
        with psycopg2.connect(url, connect_timeout=2) as conn, conn.cursor() as cursor:
            cursor.execute("SELECT to_regclass('ai_calls')")
            migrated = cursor.fetchone()[0] is not None
    except psycopg2.OperationalError:
        migrated = False
    if not migrated and not os.getenv("CI"):
        pytest.skip("needs a Postgres with the migrations applied (always runs in CI)")
    return url


@pytest.fixture
def client(database_url):
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def new_user(client) -> Callable[[], dict[str, str]]:
    """Return a function that registers a user and returns their request headers."""

    def register() -> dict[str, str]:
        user = {"email": f"{uuid.uuid4()}@example.com", "password": "only-for-this-test"}
        assert client.post("/api/v1/auth/register", json=user).status_code == 201
        token = client.post("/api/v1/auth/login", json=user).json()["access_token"]
        return {"Authorization": f"Bearer {token}"}

    return register
