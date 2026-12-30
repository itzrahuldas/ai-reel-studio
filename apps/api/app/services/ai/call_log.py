"""Records every AI provider call: model, tokens, cost and time.

A provider returns a plan or an audio file, not its token counts, so each call reports to a
list that belongs to the running pipeline. The list lives in a context variable, which keeps
reels that are generated at the same time apart. The pipeline saves the list as ``AICall`` rows.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal

import structlog
from openai.types.realtime import RealtimeResponseUsage

logger = structlog.get_logger(__name__)

PER_MILLION = Decimal(1_000_000)


@dataclass(frozen=True)
class ModelPrice:
    """US dollars per million tokens."""

    input: Decimal
    cached_input: Decimal
    cache_write: Decimal
    output: Decimal


# Standard prices from https://developers.openai.com/api/docs/pricing, read on 30 December 2026.
# gpt-6-luna costs more above 272,000 input tokens; a reel uses a few thousand.
MODEL_PRICES = {
    "gpt-6-luna": ModelPrice(
        input=Decimal("0.10"),
        cached_input=Decimal("0.01"),
        cache_write=Decimal("0.125"),
        output=Decimal("0.50"),
    ),
}


@dataclass(frozen=True)
class RealtimePrice:
    """US dollars per million tokens for a text that is read aloud."""

    text_input: Decimal
    cached_text_input: Decimal
    text_output: Decimal
    audio_output: Decimal


# From https://developers.openai.com/api/docs/models/gpt-realtime-2.1-mini, read on
# 30 December 2026.
REALTIME_PRICES = {
    "gpt-realtime-2.1-mini": RealtimePrice(
        text_input=Decimal("0.60"),
        cached_text_input=Decimal("0.06"),
        text_output=Decimal("2.40"),
        audio_output=Decimal("20"),
    ),
}


def cost_usd(model: str, usage: object) -> Decimal | None:
    """Return the price of one call, or None when the model has no price in MODEL_PRICES."""
    price = MODEL_PRICES.get(model)
    if price is None:
        return None
    details = getattr(usage, "input_tokens_details", None)
    cached = getattr(details, "cached_tokens", None) or 0
    cache_write = getattr(details, "cache_write_tokens", None) or 0
    return (
        (usage.input_tokens - cached - cache_write) * price.input
        + cached * price.cached_input
        + cache_write * price.cache_write
        + usage.output_tokens * price.output
    ) / PER_MILLION


def realtime_cost_usd(model: str, usage: RealtimeResponseUsage) -> Decimal | None:
    """Return the price of one spoken text, or None when it can't be worked out."""
    price = REALTIME_PRICES.get(model)
    output = usage.output_token_details
    if price is None or output is None or output.audio_tokens is None:
        return None
    cached = _cached_tokens(usage)
    return (
        (usage.input_tokens - cached) * price.text_input
        + cached * price.cached_text_input
        + (usage.output_tokens - output.audio_tokens) * price.text_output
        + output.audio_tokens * price.audio_output
    ) / PER_MILLION


def _cached_tokens(usage: RealtimeResponseUsage) -> int:
    details = usage.input_token_details
    return (details.cached_tokens if details else None) or 0


@dataclass
class AICallRecord:
    operation: str
    provider: str
    model: str
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    duration_ms: int = 0
    input_tokens: int | None = None
    cached_input_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: Decimal | None = None
    succeeded: bool = True
    error_type: str | None = None

    def set_usage(self, usage: object | None) -> None:
        """Copy the token counts of an OpenAI response and work out the cost."""
        if usage is None:
            return
        details = getattr(usage, "input_tokens_details", None)
        self.input_tokens = usage.input_tokens
        self.cached_input_tokens = getattr(details, "cached_tokens", None) or 0
        self.output_tokens = usage.output_tokens
        self.cost_usd = cost_usd(self.model, usage)

    def set_realtime_usage(self, usage: RealtimeResponseUsage | None) -> None:
        """Do the same for the Realtime API, which names its token counts differently."""
        if usage is None or usage.input_tokens is None or usage.output_tokens is None:
            return
        self.input_tokens = usage.input_tokens
        self.cached_input_tokens = _cached_tokens(usage)
        self.output_tokens = usage.output_tokens
        self.cost_usd = realtime_cost_usd(self.model, usage)


_calls: ContextVar[list[AICallRecord] | None] = ContextVar("ai_calls", default=None)


def start_call_log() -> list[AICallRecord]:
    """Start an empty list for this pipeline run. Every tracked call is appended to it."""
    calls: list[AICallRecord] = []
    _calls.set(calls)
    return calls


@contextmanager
def track_ai_call(operation: str, provider: str, model: str) -> Iterator[AICallRecord]:
    """Time one provider call and record it, also when it fails or is cancelled.

    A failed call without token counts has an unknown cost (None), because the provider may still
    charge for it. Retries count as one call.
    """
    call = AICallRecord(operation=operation, provider=provider, model=model)
    if provider == "mock":
        call.cost_usd = Decimal(0)
    started = time.perf_counter()
    try:
        yield call
    except BaseException as exc:
        call.succeeded = False
        call.error_type = type(exc).__name__
        raise
    finally:
        call.duration_ms = round((time.perf_counter() - started) * 1000)
        calls = _calls.get()
        if calls is not None:
            calls.append(call)
        logger.info(
            "ai_call",
            operation=call.operation,
            provider=call.provider,
            model=call.model,
            input_tokens=call.input_tokens,
            cached_input_tokens=call.cached_input_tokens,
            output_tokens=call.output_tokens,
            cost_usd=str(call.cost_usd) if call.cost_usd is not None else None,
            duration_ms=call.duration_ms,
            succeeded=call.succeeded,
            error_type=call.error_type,
        )
