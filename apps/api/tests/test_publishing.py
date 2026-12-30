"""Publishing through the real API and database. Only the Celery queue is replaced."""

import asyncio
import importlib
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import psycopg2
import pytest
from worker_imports import worker_import_context

from app.core.config import settings
from app.workers.celery_client import celery_client


@pytest.fixture
def publisher(client, new_user, monkeypatch):
    """Return a signed-in client and the ID of its connected mock account."""
    monkeypatch.setattr(settings, "APP_ENV", "development")
    monkeypatch.setattr(settings, "GENERATION_MODE", "sync")
    monkeypatch.setattr(settings, "PUBLISH_MODE", "async")
    monkeypatch.setenv("INSTAGRAM_INTEGRATION_MODE", "mock")
    monkeypatch.setattr(celery_client, "send_task", lambda *_a, **_k: SimpleNamespace(id="task-1"))
    client.headers.update(new_user())
    client.post("/api/v1/integrations/instagram/mock-connect")
    account = client.get("/api/v1/integrations/instagram/accounts").json()[0]
    return client, {"social_account_id": account["id"]}


def _rendered_reel(client, database_url: str) -> str:
    """Create a reel with a finished video, without FFmpeg, and return its address."""
    project = client.post(
        "/api/v1/reel-projects/", json={"prompt": "Reel for a coffee shop"}
    ).json()["project"]
    asset_id = str(uuid.uuid4())
    with psycopg2.connect(database_url) as conn, conn.cursor() as cursor:
        cursor.execute(
            "INSERT INTO media_assets (id, workspace_id, asset_type, s3_key, s3_bucket, mime_type, status)"
            " SELECT %s, workspace_id, 'rendered_video', 'renders/test.mp4', 'local',"
            " 'video/mp4', 'ready' FROM reel_projects WHERE id = %s",
            (asset_id, project["id"]),
        )
        cursor.execute(
            "UPDATE reel_versions SET video_asset_id = %s WHERE id = %s",
            (asset_id, project["latest_version_id"]),
        )
    return f"/api/v1/reel-projects/{project['id']}"


def test_publish_answers_with_the_queued_job(publisher, database_url):
    client, account = publisher

    response = client.post(f"{_rendered_reel(client, database_url)}/publish", json=account)

    assert response.status_code == 200
    assert response.json()["publish_job"]["celery_task_id"] == "task-1"
    assert response.json()["project"]["status"] == "publishing"


def test_a_scheduled_publish_can_be_cancelled(publisher, database_url):
    client, account = publisher
    tomorrow = (datetime.now(UTC) + timedelta(days=1)).isoformat()

    scheduled = client.post(
        f"{_rendered_reel(client, database_url)}/schedule", json=account | {"scheduled_at": tomorrow}
    )
    job_id = scheduled.json()["publish_job"]["id"]
    cancelled = client.delete(f"/api/v1/reel-projects/publish-jobs/{job_id}/schedule")

    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"


def test_one_worker_publishes_two_reels_in_a_row(publisher, database_url, monkeypatch):
    """Each task has its own event loop, so a database connection must not outlive its task."""
    client, account = publisher
    reels = [_rendered_reel(client, database_url) for _ in range(2)]
    jobs = [client.post(f"{reel}/publish", json=account).json()["publish_job"] for reel in reels]

    async def no_wait(_seconds: float) -> None:
        return None

    with worker_import_context():
        worker = importlib.import_module("app.tasks.publish_reel")
        monkeypatch.setattr(worker, "asyncio", SimpleNamespace(run=asyncio.run, sleep=no_wait))
        for job in jobs:
            worker.publish_reel_task.run(job["id"])

    statuses = [client.get(f"{reel}/publish-jobs").json()[0]["status"] for reel in reels]
    assert statuses == ["published", "published"]
