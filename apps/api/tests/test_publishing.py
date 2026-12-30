"""Publishing through the real API and database. Only the Celery queue is replaced."""

import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import psycopg2
import pytest

from app.core.config import settings
from app.workers.celery_client import celery_client

def _add_rendered_video(database_url: str, project: dict) -> None:
    """Give the reel a finished video, so that the test needs no FFmpeg."""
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


@pytest.fixture
def rendered_reel(client, new_user, database_url, monkeypatch):
    """Return a client, the path of a rendered reel and a connected mock account."""
    monkeypatch.setattr(settings, "APP_ENV", "development")
    monkeypatch.setattr(settings, "GENERATION_MODE", "sync")
    monkeypatch.setattr(settings, "PUBLISH_MODE", "async")
    monkeypatch.setenv("INSTAGRAM_INTEGRATION_MODE", "mock")
    monkeypatch.setattr(celery_client, "send_task", lambda *_a, **_k: SimpleNamespace(id="task-1"))

    client.headers.update(new_user())
    project = client.post(
        "/api/v1/reel-projects/", json={"prompt": "Reel for a coffee shop"}
    ).json()["project"]
    _add_rendered_video(database_url, project)
    client.post("/api/v1/integrations/instagram/mock-connect")
    account = client.get("/api/v1/integrations/instagram/accounts").json()[0]
    return client, f"/api/v1/reel-projects/{project['id']}", {"social_account_id": account["id"]}


def test_publish_answers_with_the_queued_job(rendered_reel):
    client, reel, account = rendered_reel

    response = client.post(f"{reel}/publish", json=account)

    assert response.status_code == 200
    assert response.json()["publish_job"]["celery_task_id"] == "task-1"
    assert response.json()["project"]["status"] == "publishing"


def test_a_scheduled_publish_can_be_cancelled(rendered_reel):
    client, reel, account = rendered_reel
    tomorrow = (datetime.now(UTC) + timedelta(days=1)).isoformat()

    scheduled = client.post(f"{reel}/schedule", json=account | {"scheduled_at": tomorrow})
    job_id = scheduled.json()["publish_job"]["id"]
    cancelled = client.delete(f"/api/v1/reel-projects/publish-jobs/{job_id}/schedule")

    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
