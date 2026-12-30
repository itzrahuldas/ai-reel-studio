"""The voice step with the real OpenAI SDK, talking to a local server instead of OpenAI."""

import base64
import json
import wave
from decimal import Decimal
from functools import partial

import pytest
import structlog
from openai import AsyncOpenAI
from websockets.asyncio.server import serve

from app.core.config import settings
from app.core.logging import configure_logging
from app.services.ai import call_log, openai_provider
from app.services.ai.call_log import start_call_log
from app.services.ai.schemas import AIProviderRuntimeError

SCRIPT = "Fresh coffee, every morning!"
HALF_A_SECOND = b"\x01\x00" * 12_000  # 24,000 samples of 16 bits are one second


def _audio(pcm: bytes) -> dict:
    return {"type": "response.output_audio.delta", "delta": base64.b64encode(pcm).decode()}


def _transcript(text: str) -> dict:
    return {"type": "response.output_audio_transcript.done", "transcript": text}


def _done(status: str = "completed", details: dict | None = None) -> dict:
    usage = {
        "input_tokens": 50,
        "output_tokens": 240,
        "total_tokens": 290,
        "input_token_details": {"text_tokens": 50, "audio_tokens": 0, "cached_tokens": 10},
        "output_token_details": {"text_tokens": 40, "audio_tokens": 200},
    }
    response = {"status": status, "status_details": details, "usage": usage}
    return {"type": "response.done", "response": response}


@pytest.fixture
async def openai_server(monkeypatch, tmp_path):
    """Answer every request with ``server.events`` and keep what the app sent."""

    class Server:
        events: list[dict] = []
        requests: list[dict] = []
        path = ""
        stay_open = False
        refusals: list[int] = []

    server = Server()
    server.requests = []
    server.refusals = []

    def refuse(connection, _request):
        if server.refusals:
            return connection.respond(server.refusals.pop(0), "no")
        return None

    async def answer(connection) -> None:
        server.path = connection.request.path
        server.requests.append(json.loads(await connection.recv()))
        for event in server.events:
            await connection.send(json.dumps(event))
        if server.stay_open:
            await connection.wait_closed()

    monkeypatch.setattr(settings, "AI_API_KEY", "test-key")
    monkeypatch.setattr(settings, "TTS_MODEL", "gpt-realtime-2.1-mini")
    monkeypatch.setattr(settings, "TTS_VOICE", "coral")
    monkeypatch.setattr(settings, "AI_MAX_RETRIES", 2)
    monkeypatch.setattr(openai_provider, "RETRY_DELAY_SECONDS", 0.01, raising=False)
    async with serve(answer, "127.0.0.1", 0, process_request=refuse) as running:
        port = running.sockets[0].getsockname()[1]
        client = partial(AsyncOpenAI, base_url=f"http://127.0.0.1:{port}/v1")
        monkeypatch.setattr(openai_provider, "AsyncOpenAI", client)
        yield server


async def _speak(tmp_path, script: str = SCRIPT):
    provider = openai_provider.OpenAITTSProvider()
    return await provider.generate_voiceover(script, None, str(tmp_path / "voice.wav"))


async def test_the_script_becomes_a_wav_file(openai_server, tmp_path):
    openai_server.events = [
        {"type": "session.created", "session": {"type": "realtime"}},
        _audio(HALF_A_SECOND),
        _audio(HALF_A_SECOND),
        _transcript("Fresh coffee every morning."),
        _done(),
    ]

    result = await _speak(tmp_path)

    with wave.open(result.audio_path) as wav_file:
        assert (wav_file.getnchannels(), wav_file.getsampwidth()) == (1, 2)
        assert wav_file.getframerate() == 24_000
        assert wav_file.readframes(wav_file.getnframes()) == HALF_A_SECOND * 2
    assert (result.duration_seconds, result.format, result.warning) == (1.0, "wav", None)


async def test_the_request_asks_for_the_script_in_the_chosen_voice(openai_server, tmp_path):
    openai_server.events = [_audio(HALF_A_SECOND), _transcript(SCRIPT), _done()]

    await _speak(tmp_path)

    assert openai_server.path == "/v1/realtime?model=gpt-realtime-2.1-mini"
    [request] = openai_server.requests
    assert request["type"] == "response.create"
    response = request["response"]
    assert "exactly as written" in response["instructions"]
    assert response["conversation"] == "none"
    assert response["output_modalities"] == ["audio"]
    assert response["audio"]["output"] == {
        "voice": "coral",
        "format": {"type": "audio/pcm", "rate": 24_000},
    }
    assert response["input"][0]["content"] == [{"type": "input_text", "text": SCRIPT}]


async def test_the_tokens_and_cost_of_the_voice_are_recorded(openai_server, tmp_path):
    openai_server.events = [_audio(HALF_A_SECOND), _transcript(SCRIPT), _done()]
    calls = start_call_log()

    await _speak(tmp_path)

    [call] = calls
    assert (call.input_tokens, call.cached_input_tokens, call.output_tokens) == (50, 10, 240)
    # 40 x $0.60 + 10 cached x $0.06 + 40 text x $2.40 + 200 audio x $20, per million tokens.
    assert call.cost_usd == Decimal("0.0041206")


@pytest.mark.parametrize(
    ("script", "spoken", "warns"),
    [
        ("Fresh coffee, every morning!", "Fresh tea every morning.", True),
        ("Save 20% today", "Save 20 today", True),
        ("Only $5", "Only 5", True),
        ("आज की चाय", "आज को चाय", True),
        ("Fresh coffee", "Sure! Fresh coffee", True),
        ("आज की चाय।", "आज की चाय", False),
        ("Don't miss it - it’s well-made", "don’t miss it, it's well made", False),
    ],
)
async def test_changed_words_give_a_warning(openai_server, tmp_path, script, spoken, warns):
    openai_server.events = [_audio(HALF_A_SECOND), _transcript(spoken), _done()]

    result = await _speak(tmp_path, script)

    assert result.warning == (openai_provider.WORDING_WARNING if warns else None)


async def test_a_refused_connection_is_tried_again(openai_server, tmp_path):
    openai_server.refusals = [503, 429]
    openai_server.events = [_audio(HALF_A_SECOND), _transcript(SCRIPT), _done()]

    result = await _speak(tmp_path)

    assert result.duration_seconds == 0.5
    assert len(openai_server.requests) == 1


@pytest.mark.parametrize(
    ("refusals", "left", "message"),
    [([429] * 5, 2, "rate limit"), ([401] * 5, 4, "request failed")],
    ids=["gives up after the retries", "a wrong key is not tried again"],
)
async def test_a_connection_that_stays_refused_is_an_error(
    openai_server, tmp_path, refusals, left, message
):
    openai_server.refusals = refusals

    with pytest.raises(AIProviderRuntimeError, match=message):
        await _speak(tmp_path)

    assert len(openai_server.refusals) == left


async def test_the_api_key_is_never_logged(openai_server, tmp_path, capsys):
    openai_server.events = [_audio(HALF_A_SECOND), _transcript(SCRIPT), _done()]
    configure_logging(log_level="DEBUG")
    try:
        await _speak(tmp_path)
    finally:
        configure_logging(log_level="INFO")

    output = capsys.readouterr()
    assert "ai_call" in output.out
    assert "test-key" not in output.out + output.err


@pytest.mark.parametrize(
    ("details", "code"),
    [
        ({"type": "failed", "error": {"code": "insufficient_quota"}}, "insufficient_quota"),
        ({"type": "incomplete", "reason": "max_output_tokens"}, "max_output_tokens"),
        (None, "failed"),
    ],
)
async def test_the_log_names_the_reason_of_a_failure(
    openai_server, tmp_path, monkeypatch, details, code
):
    openai_server.events = [_done("failed", details)]

    with structlog.testing.capture_logs() as logs:
        monkeypatch.setattr(openai_provider, "logger", structlog.get_logger())
        with pytest.raises(AIProviderRuntimeError):
            await _speak(tmp_path)

    [failure] = [entry for entry in logs if entry["event"] == "openai.tts.failed"]
    assert failure["error_code"] == code


@pytest.mark.parametrize(
    "events",
    [
        [_audio(HALF_A_SECOND), _done("incomplete")],
        [_done()],
        [{"type": "error", "error": {"type": "invalid_request_error", "message": "sk-secret"}}],
        [_audio(HALF_A_SECOND)],
    ],
    ids=["cut off", "no audio", "rejected", "connection closed early"],
)
async def test_an_unfinished_voice_is_an_error_and_not_a_file(openai_server, tmp_path, events):
    openai_server.events = events
    calls = start_call_log()

    with pytest.raises(AIProviderRuntimeError) as error:
        await _speak(tmp_path)

    assert "sk-secret" not in str(error.value)
    assert not (tmp_path / "voice.wav").exists()
    assert calls[0].succeeded is False


async def test_a_cut_off_voice_still_costs_money(openai_server, tmp_path):
    openai_server.events = [_audio(HALF_A_SECOND), _done("incomplete")]
    calls = start_call_log()

    with pytest.raises(AIProviderRuntimeError):
        await _speak(tmp_path)

    assert calls[0].cost_usd == Decimal("0.0041206")


async def test_a_silent_server_does_not_block_the_job(openai_server, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "AI_REQUEST_TIMEOUT_SECONDS", 0.2)
    openai_server.stay_open = True

    with pytest.raises(AIProviderRuntimeError, match="timed out"):
        await _speak(tmp_path)


def test_the_default_voice_model_has_a_price():
    default = type(settings).model_fields["TTS_MODEL"].default
    assert default in call_log.REALTIME_PRICES
