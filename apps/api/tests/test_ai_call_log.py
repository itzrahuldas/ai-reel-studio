"""Every AI call must be recorded with its model, tokens, cost and time."""

import asyncio
import base64
import json
import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest
import structlog
from openai.types.realtime import RealtimeResponseUsage

from app.core.config import settings
from app.core.logging import configure_logging, redact_sensitive_fields
from app.models.models import AICall, GenerationJob, JobStatus, ReelProject, ReelVersion
from app.services import reel_project
from app.services.ai import call_log, openai_provider
from app.services.ai.call_log import cost_usd, start_call_log, track_ai_call
from app.services.ai.schemas import CreativePlan, ImageAnalysisResult


PLAN = CreativePlan(
    hook="Stop scrolling",
    script="Fresh coffee every morning.",
    scenes=[],
    voiceover_text="Fresh coffee every morning.",
    subtitle_lines=[],
    caption="Fresh coffee",
    hashtags=["#coffee"],
    video_prompt="A cup of coffee",
    estimated_duration_seconds=15,
)


def _usage(input_tokens: int, output_tokens: int, cached: int = 0, cache_write: int = 0):
    return SimpleNamespace(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        input_tokens_details=SimpleNamespace(cached_tokens=cached, cache_write_tokens=cache_write),
    )


class FakeRawResponse:
    """Like the real one: the answer is only checked against the model in parse()."""

    def __init__(self, text_format, answer: str, usage: SimpleNamespace) -> None:
        self._text_format = text_format
        self._answer = answer
        body = {"usage": vars(usage) | {"input_tokens_details": vars(usage.input_tokens_details)}}
        self.http_response = SimpleNamespace(json=lambda: body)

    def parse(self) -> SimpleNamespace:
        return SimpleNamespace(output_parsed=self._text_format.model_validate_json(self._answer))


class FakeOpenAI:
    """Stands in for the OpenAI client: fixed answers, fixed token counts, no network."""

    fail_plan = False
    cut_off_plan = False
    requests: list[dict] = []

    def __init__(self, **_kwargs) -> None:
        self.responses = SimpleNamespace(with_raw_response=SimpleNamespace(parse=self._parse))
        connection = FakeRealtimeConnection()
        self.realtime = SimpleNamespace(connect=lambda **_kwargs: connection)

    async def _parse(self, *, text_format, **kwargs):
        self.requests.append(kwargs)
        await asyncio.sleep(0.03)
        if text_format is ImageAnalysisResult:
            image = ImageAnalysisResult(description="A cup of coffee.")
            return FakeRawResponse(text_format, image.model_dump_json(), _usage(1_000, 200))
        if self.fail_plan:
            raise RuntimeError("provider down sk-test-secret")
        answer = PLAN.model_dump_json()
        if self.cut_off_plan:
            answer = answer[:50]
        return FakeRawResponse(text_format, answer, _usage(3_000, 800, cached=1_000))


class FakeRealtimeConnection:
    """Speaks for one second. test_realtime_voice.py covers the messages in detail."""

    transcript = PLAN.voiceover_text

    def __init__(self) -> None:
        self.response = SimpleNamespace(create=self._create)

    async def enter(self):
        return self

    async def close(self) -> None:
        pass

    async def _create(self, **_kwargs) -> None:
        pass

    async def __aiter__(self):
        audio = base64.b64encode(b"\x01\x00" * 24_000).decode()
        usage = RealtimeResponseUsage.model_validate(
            {
                "input_tokens": 50,
                "output_tokens": 240,
                "input_token_details": {"text_tokens": 50, "cached_tokens": 0},
                "output_token_details": {"text_tokens": 40, "audio_tokens": 200},
            }
        )
        yield SimpleNamespace(type="response.output_audio.delta", delta=audio)
        yield SimpleNamespace(
            type="response.output_audio_transcript.done", transcript=self.transcript
        )
        response = SimpleNamespace(status="completed", usage=usage)
        yield SimpleNamespace(type="response.done", response=response)


class FakeDb:
    """Keeps only what a real session would keep: a rollback drops uncommitted rows."""

    def __init__(self, records: dict[type, object]) -> None:
        self.records = records
        self.pending: list[object] = []
        self.saved: list[object] = []

    async def get(self, model, _pk):
        return self.records.get(model)

    def add(self, obj) -> None:
        self.pending.append(obj)

    async def flush(self) -> None:
        for obj in self.pending:
            obj.id = obj.id or uuid.uuid4()

    async def commit(self) -> None:
        self.saved += self.pending
        self.pending = []

    async def rollback(self) -> None:
        self.pending = []

    @property
    def ai_calls(self) -> list[AICall]:
        return [obj for obj in self.saved if isinstance(obj, AICall)]


@pytest.fixture
def openai_pipeline(tmp_path, monkeypatch):
    """Run the real pipeline and the real OpenAI provider classes on a fake client."""
    for name in ("AI_PROVIDER", "IMAGE_ANALYSIS_PROVIDER", "TTS_PROVIDER"):
        monkeypatch.setattr(settings, name, "openai")
    monkeypatch.setattr(settings, "AI_API_KEY", "test-key")
    monkeypatch.setattr(settings, "AI_MODEL", "gpt-6-luna")
    monkeypatch.setattr(settings, "IMAGE_ANALYSIS_MODEL", "gpt-6-luna")
    monkeypatch.setattr(settings, "TTS_MODEL", "gpt-realtime-2.1-mini")
    monkeypatch.setattr(settings, "LOCAL_STORAGE_PATH", str(tmp_path))
    monkeypatch.setattr(openai_provider, "AsyncOpenAI", FakeOpenAI)
    monkeypatch.setattr(FakeOpenAI, "fail_plan", False)
    monkeypatch.setattr(FakeOpenAI, "cut_off_plan", False)
    monkeypatch.setattr(FakeOpenAI, "requests", [])

    image = tmp_path / "source.jpg"
    image.write_bytes(b"jpg")

    async def source_image(_db, _project):
        return image

    monkeypatch.setattr(reel_project, "_resolve_source_image_path", source_image)

    project = ReelProject(
        id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        created_by=uuid.uuid4(),
        prompt="Make a reel for a coffee shop",
        language="en",
        duration_seconds=15,
    )
    version = ReelVersion(id=uuid.uuid4(), project_id=project.id)
    job = GenerationJob(id=uuid.uuid4(), project_id=project.id, status=JobStatus.QUEUED)
    db = FakeDb({GenerationJob: job, ReelProject: project, ReelVersion: version})

    async def run() -> bool:
        return await reel_project._run_provider_pipeline_with_db(db, project.id, version.id, job.id)

    return SimpleNamespace(run=run, db=db, job=job, project=project)


def test_cost_is_tokens_times_the_price_per_million():
    # (3,000 - 1,000) x $0.10 + 1,000 cached x $0.01 + 800 x $0.50, all per million tokens.
    assert cost_usd("gpt-6-luna", _usage(3_000, 800, cached=1_000)) == Decimal("0.00061")


def test_tokens_written_to_the_cache_use_their_own_price():
    # (3,000 - 2,000) x $0.10 + 2,000 written x $0.125 + 800 x $0.50, per million tokens.
    assert cost_usd("gpt-6-luna", _usage(3_000, 800, cache_write=2_000)) == Decimal("0.00075")


def test_cost_of_a_model_without_a_price_is_unknown_not_zero():
    assert cost_usd("some-new-model", _usage(3_000, 800)) is None


async def test_each_call_of_a_reel_is_saved_with_model_tokens_cost_and_time(openai_pipeline):
    assert await openai_pipeline.run() is True

    calls = openai_pipeline.db.ai_calls
    assert [(c.operation, c.provider, c.model) for c in calls] == [
        ("image_analysis", "openai", "gpt-6-luna"),
        ("creative_plan", "openai", "gpt-6-luna"),
        ("voiceover", "openai", "gpt-realtime-2.1-mini"),
    ]
    assert [(c.input_tokens, c.cached_input_tokens, c.output_tokens) for c in calls] == [
        (1_000, 0, 200),
        (3_000, 1_000, 800),
        (50, 0, 240),
    ]
    assert [c.cost_usd for c in calls] == [
        Decimal("0.0002"),
        Decimal("0.00061"),
        Decimal("0.004126"),
    ]
    assert all(c.succeeded for c in calls)
    assert calls[0].duration_ms >= 15
    assert {c.job_id for c in calls} == {openai_pipeline.job.id}
    assert {c.project_id for c in calls} == {openai_pipeline.project.id}


async def test_a_voice_that_changed_the_words_is_shown_to_the_user(openai_pipeline, monkeypatch):
    monkeypatch.setattr(FakeRealtimeConnection, "transcript", "Fresh tea every morning.")

    assert await openai_pipeline.run() is True

    version = openai_pipeline.db.records[ReelVersion]
    assert version.edit_metadata["generation_warnings"] == [openai_provider.WORDING_WARNING]


async def test_calls_are_still_saved_when_the_generation_fails(openai_pipeline, monkeypatch):
    monkeypatch.setattr(FakeOpenAI, "fail_plan", True)

    assert await openai_pipeline.run() is False

    image, plan = openai_pipeline.db.ai_calls
    assert (image.succeeded, image.cost_usd) == (True, Decimal("0.0002"))
    assert (plan.succeeded, plan.error_type, plan.cost_usd) == (False, "RuntimeError", None)


async def test_a_badly_shaped_answer_still_costs_money(openai_pipeline, monkeypatch):
    monkeypatch.setattr(FakeOpenAI, "cut_off_plan", True)

    assert await openai_pipeline.run() is False

    plan = openai_pipeline.db.ai_calls[1]
    assert (plan.succeeded, plan.error_type) == (False, "ValidationError")
    assert (plan.input_tokens, plan.output_tokens) == (3_000, 800)
    assert plan.cost_usd == Decimal("0.00061")


async def test_a_cancelled_call_is_not_recorded_as_a_success():
    calls = start_call_log()

    async def slow_call() -> None:
        with track_ai_call("creative_plan", "openai", "gpt-6-luna"):
            await asyncio.sleep(10)

    with pytest.raises(TimeoutError):
        await asyncio.wait_for(slow_call(), timeout=0.01)

    assert (calls[0].succeeded, calls[0].error_type) == (False, "CancelledError")


async def test_mock_calls_are_recorded_as_free(openai_pipeline, monkeypatch):
    for name in ("AI_PROVIDER", "IMAGE_ANALYSIS_PROVIDER", "TTS_PROVIDER"):
        monkeypatch.setattr(settings, name, "mock")

    assert await openai_pipeline.run() is True

    calls = openai_pipeline.db.ai_calls
    assert [c.operation for c in calls] == ["image_analysis", "creative_plan", "voiceover"]
    assert {(c.provider, c.model, c.cost_usd, c.input_tokens) for c in calls} == {
        ("mock", "mock", Decimal(0), None)
    }


async def test_two_reels_at_the_same_time_do_not_mix_their_calls():
    async def reel(name: str) -> list[str]:
        calls = start_call_log()
        for _ in range(3):
            with track_ai_call(name, "mock", "mock"):
                await asyncio.sleep(0.001)
        return [call.operation for call in calls]

    assert await asyncio.gather(reel("a"), reel("b")) == [["a"] * 3, ["b"] * 3]


async def test_token_counts_are_readable_in_the_log(openai_pipeline, capsys, monkeypatch):
    configure_logging(log_level="INFO", log_format="json")
    monkeypatch.setattr(call_log, "logger", structlog.get_logger("test.ai_call"))
    await openai_pipeline.run()

    lines = [json.loads(x) for x in capsys.readouterr().out.splitlines() if x.startswith("{")]
    plan = next(x for x in lines if x["event"] == "ai_call" and x["operation"] == "creative_plan")
    assert (plan["input_tokens"], plan["output_tokens"]) == (3_000, 800)
    assert plan["cost_usd"] == "0.00061"


def test_a_secret_in_a_token_count_field_is_still_hidden():
    event = redact_sensitive_fields(None, "info", {"input_tokens": "sk-secret", "token": 5})
    assert event == {"input_tokens": "[REDACTED]", "token": "[REDACTED]"}


def test_the_api_returns_the_totals_of_a_reel_only_to_its_owner(
    openai_pipeline, client, new_user, monkeypatch
):
    monkeypatch.setattr(settings, "GENERATION_MODE", "sync")
    owner, stranger = new_user(), new_user()
    created = client.post(
        "/api/v1/reel-projects/", json={"prompt": "Reel for a coffee shop"}, headers=owner
    )
    reel = f"/api/v1/reel-projects/{created.json()['project']['id']}"
    assert client.post(f"{reel}/regenerate", headers=owner).status_code == 201

    usage = client.get(f"{reel}/ai-usage", headers=owner).json()
    assert client.get(f"{reel}/ai-usage", headers=stranger).status_code == 404

    # Two versions of the reel, three calls each.
    assert [call["operation"] for call in usage["calls"]] == [
        "image_analysis", "creative_plan", "voiceover",
    ] * 2
    assert usage["input_tokens"] == 2 * (1_000 + 3_000 + 50)
    assert usage["output_tokens"] == 2 * (200 + 800 + 240)
    assert usage["cost_usd"] == pytest.approx(2 * (0.0002 + 0.00061 + 0.004126))
    assert usage["calls_without_cost"] == 0
    assert usage["duration_ms"] == sum(call["duration_ms"] for call in usage["calls"])


def test_the_default_text_models_have_a_price():
    fields = type(settings).model_fields
    assert fields["AI_MODEL"].default in call_log.MODEL_PRICES
    assert fields["IMAGE_ANALYSIS_MODEL"].default in call_log.MODEL_PRICES


@pytest.mark.parametrize(
    ("effort", "expected"),
    [
        ("none", {"reasoning": {"effort": "none"}, "temperature": 0.7}),
        ("low", {"reasoning": {"effort": "low"}}),
        ("", {"temperature": 0.7}),
    ],
)
async def test_temperature_is_only_sent_when_reasoning_is_off(
    openai_pipeline, monkeypatch, effort, expected
):
    monkeypatch.setattr(settings, "AI_REASONING_EFFORT", effort)
    monkeypatch.setattr(settings, "AI_GENERATION_TEMPERATURE", 0.7)

    await openai_pipeline.run()

    plan_request = FakeOpenAI.requests[-1]
    sent = {k: v for k, v in plan_request.items() if k in {"reasoning", "temperature"}}
    assert sent == expected


def test_a_failed_generation_keeps_its_calls_in_the_database(
    openai_pipeline, client, new_user, monkeypatch
):
    monkeypatch.setattr(settings, "GENERATION_MODE", "sync")
    monkeypatch.setattr(FakeOpenAI, "fail_plan", True)
    owner = new_user()
    created = client.post(
        "/api/v1/reel-projects/", json={"prompt": "Reel for a coffee shop"}, headers=owner
    )
    reel = f"/api/v1/reel-projects/{created.json()['project']['id']}"

    usage = client.get(f"{reel}/ai-usage", headers=owner).json()

    assert [(c["operation"], c["succeeded"]) for c in usage["calls"]] == [
        ("image_analysis", True),
        ("creative_plan", False),
    ]
    assert usage["calls_without_cost"] == 1
