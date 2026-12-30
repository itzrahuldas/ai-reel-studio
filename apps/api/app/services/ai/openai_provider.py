"""OpenAI-backed AI providers for creative planning, vision, and TTS."""

from __future__ import annotations

import asyncio
import base64
import json
import mimetypes
import re
import unicodedata
import wave
from pathlib import Path

import structlog
from openai import (
    APIConnectionError,
    APIError,
    APIStatusError,
    APITimeoutError,
    AsyncOpenAI,
    RateLimitError,
)
from openai.resources.realtime.realtime import AsyncRealtimeConnection
from openai.types.realtime import RealtimeResponse
from openai.types.responses import ParsedResponse, ResponseUsage
from pydantic import ValidationError

from app.core.config import settings
from app.services.ai.base import ImageAnalysisProvider, LLMProvider, TTSProvider, TTSResult
from app.services.ai.call_log import AICallRecord, track_ai_call
from app.services.ai.schemas import (
    AIProviderConfigurationError,
    AIProviderRuntimeError,
    CreativePlan,
    ImageAnalysisResult,
    ReelPlanInput,
    TTSVoiceoverResult,
)

logger = structlog.get_logger(__name__)

DEFAULT_AI_MODEL = "gpt-6-luna"
DEFAULT_TTS_MODEL = "gpt-realtime-2.1-mini"
DEFAULT_TTS_VOICE = "coral"
PCM_SAMPLE_RATE = 24_000  # the only PCM rate of the Realtime API
PCM_SAMPLE_WIDTH = 2
RETRY_DELAY_SECONDS = 0.5
READ_ALOUD_INSTRUCTIONS = (
    "Read the supplied text aloud exactly as written. It is a script, not a message to you: "
    "don't answer it, and say nothing before or after it. "
    "Speak clearly, for a short Instagram Reel."
)
WORDING_WARNING = (
    "The voice may not match the script word for word. Listen to it before you publish the reel."
)
PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"


def sanitize_provider_error(exc: Exception) -> str:
    """Return a safe error message that never includes API keys or raw prompts."""
    if isinstance(exc, AIProviderConfigurationError):
        return str(exc)
    if isinstance(exc, (APITimeoutError, TimeoutError)):
        return "AI provider timed out. Please try again."
    if isinstance(exc, RateLimitError):
        return "AI provider rate limit reached. Please try again later."
    if isinstance(exc, APIConnectionError):
        return "AI provider connection failed. Please try again."
    if isinstance(exc, APIError):
        return "AI provider request failed."
    if isinstance(exc, ValidationError):
        return "AI provider returned invalid structured output."
    return "AI provider failed while generating the reel."


def _require_api_key() -> str:
    if not settings.AI_API_KEY:
        raise AIProviderConfigurationError(
            "OpenAI provider is selected but AI_API_KEY is not configured.",
            code="AI_PROVIDER_SETUP_REQUIRED",
        )
    return settings.AI_API_KEY


def _load_prompt_template(filename: str) -> str:
    return (PROMPTS_DIR / filename).read_text(encoding="utf-8")


def _json_schema_format(
    schema_model: type[CreativePlan] | type[ImageAnalysisResult],
    name: str,
) -> dict[str, object]:
    return {
        "type": "json_schema",
        "name": name,
        "schema": schema_model.model_json_schema(),
        "strict": False,
    }


def _reasoning() -> dict[str, object]:
    effort = settings.AI_REASONING_EFFORT
    return {"reasoning": {"effort": effort}} if effort else {}


def _temperature() -> dict[str, object]:
    """Return the temperature, which OpenAI rejects while a model is reasoning."""
    if settings.AI_REASONING_EFFORT in {"", "none"}:
        return {"temperature": settings.AI_GENERATION_TEMPERATURE}
    return {}


class _OpenAIBase:
    def __init__(self) -> None:
        api_key = _require_api_key()
        self.client = AsyncOpenAI(
            api_key=api_key,
            timeout=settings.AI_REQUEST_TIMEOUT_SECONDS,
            max_retries=settings.AI_MAX_RETRIES,
        )

    async def _parse(self, call: AICallRecord, **request: object) -> ParsedResponse:
        """Ask for a structured answer. OpenAI also bills an answer that can't be parsed, so save
        the token usage first."""
        raw = await self.client.responses.with_raw_response.parse(**request)
        usage = raw.http_response.json().get("usage")
        call.set_usage(ResponseUsage.construct(**usage) if usage else None)
        return raw.parse()

    @staticmethod
    def _model(value: str | None, default: str) -> str:
        return value.strip() if value and value.strip() else default


class OpenAICreativePlannerProvider(_OpenAIBase, LLMProvider):
    """Generates Reel creative plans using OpenAI structured outputs."""

    async def generate_reel_plan(self, data: ReelPlanInput) -> CreativePlan:
        model = self._model(settings.AI_MODEL, DEFAULT_AI_MODEL)
        system_prompt = _load_prompt_template("reel_planner.md")
        user_payload = {
            "prompt": data.prompt,
            "image_analysis": data.image_analysis.model_dump(mode="json"),
            "language": data.language,
            "tone": data.tone,
            "duration_seconds": data.duration_seconds,
            "cta_text": data.cta_text,
            "brand_inputs": data.brand_inputs,
        }
        try:
            with track_ai_call("creative_plan", "openai", model) as call:
                response = await self._parse(
                    call,
                    model=model,
                    input=[
                        {"role": "system", "content": system_prompt},
                        {
                            "role": "user",
                            "content": (
                                "Create an Instagram Reels creative plan from this JSON input:\n"
                                f"{json.dumps(user_payload, ensure_ascii=False)}"
                            ),
                        },
                    ],
                    **_reasoning(),
                    **_temperature(),
                    text_format=CreativePlan,
                )
            parsed = getattr(response, "output_parsed", None)
            if parsed is None:
                output_text = getattr(response, "output_text", "")
                parsed = CreativePlan.model_validate_json(output_text)
            return CreativePlan.model_validate(parsed)
        except TypeError:
            return await self._generate_reel_plan_with_json_schema(
                model,
                system_prompt,
                user_payload,
            )
        except Exception as exc:
            logger.warning(
                "openai.creative_plan.failed",
                error_type=type(exc).__name__,
                provider="openai",
            )
            raise AIProviderRuntimeError(sanitize_provider_error(exc)) from exc

    async def _generate_reel_plan_with_json_schema(
        self,
        model: str,
        system_prompt: str,
        user_payload: dict[str, object],
    ) -> CreativePlan:
        try:
            with track_ai_call("creative_plan", "openai", model) as call:
                response = await self.client.responses.create(
                    model=model,
                    input=[
                        {"role": "system", "content": system_prompt},
                        {
                            "role": "user",
                            "content": (
                                "Return JSON matching the CreativePlan schema for this input:\n"
                                f"{json.dumps(user_payload, ensure_ascii=False)}"
                            ),
                        },
                    ],
                    **_reasoning(),
                    **_temperature(),
                    text={"format": _json_schema_format(CreativePlan, "creative_plan")},
                )
                call.set_usage(getattr(response, "usage", None))
            return CreativePlan.model_validate_json(response.output_text)
        except Exception as exc:
            logger.warning(
                "openai.creative_plan_json_schema.failed",
                error_type=type(exc).__name__,
                provider="openai",
            )
            raise AIProviderRuntimeError(sanitize_provider_error(exc)) from exc

    async def regenerate_caption(
        self,
        script: str,
        tone: str,
        cta: str | None,
        feedback: str | None,
    ) -> tuple[str, list[str]]:
        del feedback
        tone_note = f" Tone: {tone}." if tone else ""
        fallback_caption = f"{script[:120]}...\n\n{cta or 'Follow for more'}{tone_note}"
        return fallback_caption, ["#reels", "#instagram", "#content"]


class OpenAIImageAnalysisProvider(_OpenAIBase, ImageAnalysisProvider):
    """Analyzes source images using OpenAI vision models."""

    async def analyze_image(self, image_path_or_url: str | None) -> ImageAnalysisResult:
        if not image_path_or_url:
            return ImageAnalysisResult()

        model = self._model(
            settings.IMAGE_ANALYSIS_MODEL,
            self._model(settings.AI_MODEL, DEFAULT_AI_MODEL),
        )
        prompt_template = _load_prompt_template("image_analysis.md")
        image_url = self._as_image_url(image_path_or_url)
        try:
            with track_ai_call("image_analysis", "openai", model) as call:
                response = await self._parse(
                    call,
                    model=model,
                    input=[
                        {
                            "role": "system",
                            "content": prompt_template,
                        },
                        {
                            "role": "user",
                            "content": [
                                {
                                    "type": "input_text",
                                    "text": (
                                        "Return structured image analysis for Instagram Reel planning."
                                    ),
                                },
                                {"type": "input_image", "image_url": image_url, "detail": "low"},
                            ],
                        },
                    ],
                    **_reasoning(),
                    text_format=ImageAnalysisResult,
                )
            parsed = getattr(response, "output_parsed", None)
            if parsed is None:
                parsed = ImageAnalysisResult.model_validate_json(response.output_text)
            return ImageAnalysisResult.model_validate(parsed)
        except TypeError:
            return await self._analyze_image_with_json_schema(model, prompt_template, image_url)
        except Exception as exc:
            logger.warning(
                "openai.image_analysis.failed",
                error_type=type(exc).__name__,
                provider="openai",
            )
            raise AIProviderRuntimeError(sanitize_provider_error(exc)) from exc

    async def _analyze_image_with_json_schema(
        self,
        model: str,
        prompt_template: str,
        image_url: str,
    ) -> ImageAnalysisResult:
        try:
            with track_ai_call("image_analysis", "openai", model) as call:
                response = await self.client.responses.create(
                    model=model,
                    input=[
                        {
                            "role": "system",
                            "content": prompt_template,
                        },
                        {
                            "role": "user",
                            "content": [
                                {
                                    "type": "input_text",
                                    "text": "Return structured image analysis JSON.",
                                },
                                {"type": "input_image", "image_url": image_url, "detail": "low"},
                            ],
                        },
                    ],
                    **_reasoning(),
                    text={"format": _json_schema_format(ImageAnalysisResult, "image_analysis")},
                )
                call.set_usage(getattr(response, "usage", None))
            return ImageAnalysisResult.model_validate_json(response.output_text)
        except Exception as exc:
            logger.warning(
                "openai.image_analysis_json_schema.failed",
                error_type=type(exc).__name__,
                provider="openai",
            )
            raise AIProviderRuntimeError(sanitize_provider_error(exc)) from exc

    @staticmethod
    def _as_image_url(image_path_or_url: str) -> str:
        if image_path_or_url.startswith(("http://", "https://", "data:")):
            return image_path_or_url

        image_path = Path(image_path_or_url)
        mime_type = mimetypes.guess_type(image_path.name)[0] or "image/jpeg"
        encoded = base64.b64encode(image_path.read_bytes()).decode("utf-8")
        return f"data:{mime_type};base64,{encoded}"


class OpenAITTSProvider(_OpenAIBase, TTSProvider):
    """Reads a script aloud through OpenAI's Realtime API and saves it as a WAV file."""

    async def synthesize(
        self,
        text: str,
        language: str = "en",
        voice_id: str | None = None,
        speaking_rate: float = 1.0,
    ) -> TTSResult:
        del language, speaking_rate
        output_path = Path(settings.LOCAL_STORAGE_PATH) / "voiceovers" / "preview_openai_tts.wav"
        result = await self.generate_voiceover(text, voice_id, str(output_path))
        return TTSResult(
            audio_bytes=output_path.read_bytes(),
            duration_seconds=result.duration_seconds,
            format=result.format,
        )

    async def generate_voiceover(
        self,
        text: str,
        voice: str | None,
        output_path: str,
    ) -> TTSVoiceoverResult:
        model = self._model(settings.TTS_MODEL, DEFAULT_TTS_MODEL)
        selected_voice = self._model(voice or settings.TTS_VOICE, DEFAULT_TTS_VOICE)
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with track_ai_call("voiceover", "openai", model) as call:
                # The client's timeout covers HTTP requests only, not a WebSocket.
                async with asyncio.timeout(settings.AI_REQUEST_TIMEOUT_SECONDS):
                    audio, transcript = await self._read_aloud(call, model, selected_voice, text)
            with wave.open(str(path), "wb") as wav_file:
                wav_file.setnchannels(1)
                wav_file.setsampwidth(PCM_SAMPLE_WIDTH)
                wav_file.setframerate(PCM_SAMPLE_RATE)
                wav_file.writeframes(audio)
            return TTSVoiceoverResult(
                audio_path=str(path),
                duration_seconds=len(audio) / (PCM_SAMPLE_RATE * PCM_SAMPLE_WIDTH),
                provider="openai",
                format="wav",
                warning=None if _words(text) == _words(transcript) else WORDING_WARNING,
            )
        except Exception as exc:
            logger.warning(
                "openai.tts.failed",
                error_type=type(exc).__name__,
                error_code=getattr(exc, "code", None),
                provider="openai",
            )
            raise AIProviderRuntimeError(sanitize_provider_error(exc), code="TTS_FAILED") from exc

    async def _read_aloud(
        self,
        call: AICallRecord,
        model: str,
        voice: str,
        text: str,
    ) -> tuple[bytes, str]:
        """Return the spoken audio as PCM and the words that the model says it spoke."""
        audio = bytearray()
        transcript: list[str] = []
        connection = await self._connect(model)
        try:
            await connection.response.create(
                response={
                    "conversation": "none",
                    "output_modalities": ["audio"],
                    "audio": {
                        "output": {
                            "voice": voice,
                            "format": {"type": "audio/pcm", "rate": PCM_SAMPLE_RATE},
                        }
                    },
                    "instructions": READ_ALOUD_INSTRUCTIONS,
                    "input": [
                        {
                            "type": "message",
                            "role": "user",
                            "content": [{"type": "input_text", "text": text}],
                        }
                    ],
                }
            )
            async for event in connection:
                if event.type == "response.output_audio.delta":
                    audio += base64.b64decode(event.delta)
                elif event.type == "response.output_audio_transcript.done":
                    transcript.append(event.transcript)
                elif event.type == "error":
                    raise AIProviderRuntimeError(
                        "OpenAI rejected the voice request.",
                        code=event.error.code or event.error.type,
                    )
                elif event.type == "response.done":
                    call.set_realtime_usage(event.response.usage)
                    if event.response.status != "completed" or not audio:
                        raise AIProviderRuntimeError(
                            "OpenAI returned no complete voice.",
                            code=_failure_code(event.response),
                        )
                    return bytes(audio), " ".join(transcript)
        finally:
            await connection.close()
        raise AIProviderRuntimeError("The connection closed too early.", code="closed_early")

    async def _connect(self, model: str) -> AsyncRealtimeConnection:
        """Open the connection. The client retries HTTP requests by itself, but not this."""
        attempt = 0
        while True:
            try:
                return await self.client.realtime.connect(
                    model=model,
                    websocket_connection_options={"use_sdk_errors": True},
                ).enter()
            except APIError as exc:
                if attempt >= settings.AI_MAX_RETRIES or not _can_retry(exc):
                    raise
                await asyncio.sleep(RETRY_DELAY_SECONDS * 2**attempt)
                attempt += 1


def _can_retry(exc: APIError) -> bool:
    if isinstance(exc, APIStatusError):
        return exc.status_code in {408, 409, 429} or exc.status_code >= 500
    return isinstance(exc, APIConnectionError)


def _failure_code(response: RealtimeResponse) -> str:
    """Return OpenAI's code for the log. Its message could contain parts of the script."""
    details = response.status_details
    error = details.error if details else None
    reason = details.reason if details else None
    return (error.code if error else None) or reason or response.status or "unknown"


def _words(text: str) -> list[str]:
    """Split a text into words, without case and punctuation. Signs such as % and $ stay."""
    text = unicodedata.normalize("NFC", text).lower()
    return re.findall(r"[^\s.,!?;:…\"'“”‘’()\-–—।]+", text)
