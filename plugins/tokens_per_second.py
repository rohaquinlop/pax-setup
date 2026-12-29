"""Live generation speed and token count in the status row, ported from `tokens-per-second.ts`."""

import json
import time
from collections.abc import Sequence

from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability, AgentCapability, on_event
from pydantic_ai.messages import (
    ModelResponse,
    PartDeltaEvent,
    TextPartDelta,
    ThinkingPartDelta,
    ToolCallPartDelta,
)
from pydantic_ai.models import ModelRequestContext
from pydantic_ai_pax.plugins import Plugin, SessionStart, StatusSegment

LIVE_UPDATE_INTERVAL_SECONDS = 0.25
CHARS_PER_TOKEN = 4


def _format_speed(tps: float) -> str:
    if not (tps > 0) or tps == float('inf'):
        return '—'
    if tps >= 100:
        return f'{tps:.0f}'
    return f'{tps:.1f}'


def _delta_chars(delta: object) -> int:
    if isinstance(delta, TextPartDelta):
        return len(delta.content_delta)
    if isinstance(delta, ThinkingPartDelta):
        return len(delta.content_delta or '')
    if isinstance(delta, ToolCallPartDelta):
        if isinstance(delta.args_delta, str):
            return len(delta.args_delta)
        if delta.args_delta is not None:
            return len(json.dumps(delta.args_delta))
    return 0


def _speed_from_message(message: ModelResponse) -> str:
    output_tokens = message.usage.output_tokens
    duration = message.duration
    if output_tokens > 0 and duration is not None and duration.total_seconds() > 0:
        tps = output_tokens / duration.total_seconds()
        return f'{_format_speed(tps)} tok/s'
    return '— tok/s'


class _SpeedCapability(AbstractCapability[None]):
    def __init__(self, plugin: 'TokensPerSecond') -> None:
        self._plugin = plugin

    async def before_model_request(
        self, ctx: RunContext[None], request_context: ModelRequestContext
    ) -> ModelRequestContext:
        if self._plugin._is_main_run(ctx):
            self._plugin._start_request()
        return request_context

    @on_event(PartDeltaEvent)
    async def _on_delta(self, ctx: RunContext[None], event: PartDeltaEvent) -> None:
        if not self._plugin._is_main_run(ctx):
            return
        chars = _delta_chars(event.delta)
        if chars:
            self._plugin._record_delta(chars)

    async def after_model_request(
        self, ctx: RunContext[None], *, request_context: ModelRequestContext, response: ModelResponse
    ) -> ModelResponse:
        if self._plugin._is_main_run(ctx):
            self._plugin._finish_response(response)
        return response


class TokensPerSecond(Plugin):
    """Show streaming and completed generation speed in the footer's plugin group."""

    def __init__(self, host, settings) -> None:
        super().__init__(host, settings)
        self._status = ''
        self._started_at: float | None = None
        self._first_delta_at: float | None = None
        self._streamed_chars = 0
        self._last_live_update = 0.0

    def get_status_segments(self) -> Sequence[StatusSegment]:
        return (lambda: self._status,)

    def get_capabilities(self) -> Sequence[AgentCapability[None]]:
        return (_SpeedCapability(self),)

    async def on_session_start(self, event: SessionStart) -> None:
        self._reset_stream()
        self._status = self._last_message_speed()

    def _is_main_run(self, ctx: RunContext[None]) -> bool:
        session = self.host.session_id
        return ctx.conversation_id is None or session is None or ctx.conversation_id == session

    def _reset_stream(self) -> None:
        self._started_at = None
        self._first_delta_at = None
        self._streamed_chars = 0
        self._last_live_update = 0.0

    def _start_request(self) -> None:
        self._reset_stream()
        self._started_at = time.perf_counter()
        self._status = '… tok/s'

    def _record_delta(self, chars: int) -> None:
        now = time.perf_counter()
        if self._first_delta_at is None:
            self._first_delta_at = now
        self._streamed_chars += chars
        if now - self._last_live_update < LIVE_UPDATE_INTERVAL_SECONDS:
            return
        self._last_live_update = now
        assert self._first_delta_at is not None
        seconds = now - self._first_delta_at
        estimated_tokens = self._streamed_chars / CHARS_PER_TOKEN
        tps = estimated_tokens / seconds if seconds > 0 else 0
        self._status = f'{tps:.0f} tok/s'

    def _finish_response(self, response: ModelResponse) -> None:
        output_tokens = response.usage.output_tokens
        duration = response.duration.total_seconds() if response.duration is not None else None
        if duration is None and self._started_at is not None:
            duration = time.perf_counter() - self._started_at
        if (
            duration is not None
            and duration > 0
            and self._first_delta_at is not None
            and self._started_at is not None
        ):
            time_to_first_token = self._first_delta_at - self._started_at
            decode = duration - time_to_first_token
            if decode > 0.05:
                duration = decode
        if output_tokens > 0 and duration is not None and duration > 0:
            tps = output_tokens / duration
            self._status = f'{_format_speed(tps)} tok/s'
        else:
            self._status = '— tok/s'
        self._reset_stream()

    def _last_message_speed(self) -> str:
        for message in reversed(self.host.conversation.messages):
            if isinstance(message, ModelResponse):
                return _speed_from_message(message)
        return '— tok/s'
