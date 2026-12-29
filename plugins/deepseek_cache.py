"""Prefix-cache telemetry and diagnostics, ported from pi-deepseek-cache."""

import hashlib
import json
import math
import re
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

import anyio
from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability, AgentCapability
from pydantic_ai.messages import ModelMessagesTypeAdapter, ModelResponse
from pydantic_ai.models import ModelRequestContext
from pydantic_ai_pax.plugins import (
    Command,
    ConversationChanged,
    Plugin,
    SessionEnd,
    SessionStart,
    StatusSegment,
)

MAX_HISTORY_POINTS = 100
MAX_SESSION_AGE_SECONDS = 30 * 24 * 60 * 60
CLEANUP_INTERVAL_SECONDS = 24 * 60 * 60

STATE_DIR = Path.home() / '.pi' / 'agent' / 'extensions' / 'deepseek-cache'
SUMMARY_CACHE_FILE = STATE_DIR / 'summary-cache.json'
CLEANUP_MARKER = STATE_DIR / '.last-cleanup'


@dataclass(frozen=True)
class PricingTier:
    cache_hit_per_m: float
    cache_miss_per_m: float
    output_per_m: float


@dataclass(frozen=True)
class CreditTier:
    cache_hit_per_token: float
    cache_miss_per_token: float
    output_per_token: float


@dataclass(frozen=True)
class IndexedPricing:
    tier: PricingTier
    note: str | None = None


@dataclass(frozen=True)
class AggregateSavings:
    saved_usd: float
    saved_credits: float
    unpriced_sessions: int
    has_usd_sessions: bool
    has_credit_sessions: bool


@dataclass
class Stats:
    cache_read: int = 0
    input: int = 0
    cache_write: int = 0
    turns: int = 0
    model_id: str | None = None
    provider: str | None = None
    cost: dict[str, float] | None = None

    def to_dict(self) -> dict[str, object]:
        data: dict[str, object] = {
            'cacheRead': self.cache_read,
            'input': self.input,
            'cacheWrite': self.cache_write,
            'turns': self.turns,
        }
        if self.model_id:
            data['modelId'] = self.model_id
        if self.provider:
            data['provider'] = self.provider
        if self.cost:
            data['cost'] = self.cost
        return data

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> 'Stats':
        raw_cost = data.get('cost')
        cost = raw_cost if isinstance(raw_cost, dict) else None
        return cls(
            cache_read=_as_int(data.get('cacheRead')),
            input=_as_int(data.get('input')),
            cache_write=_as_int(data.get('cacheWrite')),
            turns=_as_int(data.get('turns')),
            model_id=data.get('modelId') if isinstance(data.get('modelId'), str) else None,
            provider=data.get('provider') if isinstance(data.get('provider'), str) else None,
            cost={k: float(v) for k, v in cost.items() if isinstance(v, (int, float))} if cost else None,
        )


@dataclass
class HistoryPoint:
    turn: int
    hit_rate: float
    timestamp: int

    def to_dict(self) -> dict[str, object]:
        return {'turn': self.turn, 'hitRate': self.hit_rate, 'timestamp': self.timestamp}

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> 'HistoryPoint | None':
        turn = data.get('turn')
        hit_rate = data.get('hitRate')
        timestamp = data.get('timestamp')
        if not isinstance(turn, int) or not isinstance(hit_rate, (int, float)) or not isinstance(timestamp, (int, float)):
            return None
        return cls(turn=turn, hit_rate=float(hit_rate), timestamp=int(timestamp))


@dataclass
class AggregateResult:
    stats: Stats
    session_count: int
    savings: AggregateSavings


def _as_int(value: object) -> int:
    return value if isinstance(value, int) else 0


DEEPSEEK_FLASH = PricingTier(0.006, 0.30, 1.20)
DEEPSEEK_PRO = PricingTier(0.044, 1.32, 3.96)
MIMO_FLASH = PricingTier(0.0028, 0.14, 0.28)
MIMO_PRO = PricingTier(0.0036, 0.435, 0.87)
MIMO_V25_ULTRASPEED = PricingTier(0.0108, 1.305, 2.61)
MIMO_V26_ULTRASPEED = PricingTier(0.036, 4.35, 8.7)

DEEPSEEK_NOTE = 'DeepSeek peak rates; off-peak is 50% lower'
PRICING_INDEX: dict[str, IndexedPricing] = {
    'deepseek-flash': IndexedPricing(DEEPSEEK_FLASH, DEEPSEEK_NOTE),
    'deepseek-v4-flash': IndexedPricing(DEEPSEEK_FLASH, DEEPSEEK_NOTE),
    'deepseek-v4-flash-vision-exp': IndexedPricing(DEEPSEEK_FLASH, DEEPSEEK_NOTE),
    'deepseek-v4-pro': IndexedPricing(DEEPSEEK_PRO, DEEPSEEK_NOTE),
    'mimo-v2.5': IndexedPricing(MIMO_FLASH),
    'mimo-v2.5-pro': IndexedPricing(MIMO_PRO),
    'mimo-v2.5-pro-ultraspeed': IndexedPricing(MIMO_V25_ULTRASPEED),
    'mimo-v2.6-flash': IndexedPricing(MIMO_FLASH),
    'mimo-v2.6-pro': IndexedPricing(MIMO_PRO),
    'mimo-v2.6-pro-ultraspeed': IndexedPricing(MIMO_V26_ULTRASPEED),
}

MIMO_FLASH_CREDITS = CreditTier(2, 100, 200)
MIMO_PRO_CREDITS = CreditTier(2.5, 300, 600)
CREDIT_INDEX: dict[str, CreditTier | None] = {
    'mimo-v2.5': MIMO_FLASH_CREDITS,
    'mimo-v2.5-pro': MIMO_PRO_CREDITS,
    'mimo-v2.6-flash': MIMO_FLASH_CREDITS,
    'mimo-v2.6-pro': MIMO_PRO_CREDITS,
    'mimo-v2.5-pro-ultraspeed': None,
    'mimo-v2.6-pro-ultraspeed': None,
}


def model_tail(model_id: str) -> str:
    return model_id.rsplit('/', 1)[-1]


def is_cache_optimized_model(model_id: str, provider: str) -> bool:
    tail = model_tail(model_id).lower()
    return (
        tail.startswith(('deepseek-', 'mimo-'))
        or provider in ('deepseek', 'xiaomi')
        or provider.startswith('xiaomi-token-plan-')
    )


def calc_hit_rate(cache_read: int, cache_miss: int, cache_write: int = 0) -> float:
    denominator = cache_read + cache_miss + cache_write
    return cache_read / denominator * 100 if denominator > 0 else 0.0


def estimate_savings(cache_read: int, cache_miss: int, output: int, tier: PricingTier) -> float:
    cache_hit_cost = cache_read * tier.cache_hit_per_m / 1_000_000
    cache_miss_cost = cache_miss * tier.cache_miss_per_m / 1_000_000
    output_cost = output * tier.output_per_m / 1_000_000
    without_cache = (cache_read + cache_miss) * tier.cache_miss_per_m / 1_000_000 + output_cost
    return without_cache - (cache_hit_cost + cache_miss_cost + output_cost)


def resolve_display_unit(provider: str | None) -> str:
    return 'credits' if provider and provider.startswith('xiaomi-token-plan-') else 'usd'


def resolve_pricing(model_id: str | None, cost: dict[str, float] | None = None) -> IndexedPricing | None:
    if model_id:
        entry = PRICING_INDEX.get(model_tail(model_id))
        if entry is not None:
            return entry
    if cost and cost.get('cacheRead', 0) > 0:
        return IndexedPricing(
            PricingTier(
                cache_hit_per_m=cost.get('cacheRead', 0),
                cache_miss_per_m=cost.get('input', 0),
                output_per_m=cost.get('output', 0),
            )
        )
    return None


def resolve_credit_tier(model_id: str | None) -> CreditTier | None:
    if not model_id:
        return None
    tail = model_tail(model_id)
    best_key: str | None = None
    for key in CREDIT_INDEX:
        if tail.startswith(key) and (best_key is None or len(key) > len(best_key)):
            best_key = key
    return CREDIT_INDEX[best_key] if best_key is not None else None


def estimate_credit_savings(cache_read: int, tier: CreditTier) -> float:
    return cache_read * (tier.cache_miss_per_token - tier.cache_hit_per_token)


def format_usd(value: float) -> str:
    if not math.isfinite(value) or value <= 0:
        return '$0.00'
    return f'${value:.2f}' if value >= 0.01 else '< $0.01'


def format_credits(value: float) -> str:
    if not math.isfinite(value) or value <= 0:
        return '0 credits'
    for scale, suffix in ((1e12, 'T'), (1e9, 'B'), (1e6, 'M'), (1e3, 'K')):
        if value < scale:
            continue
        number = value / scale
        digits = 1 if number >= 10 else 2
        return f"{re.sub(r'\\.0+$', '', f'{number:.{digits}f}')}{suffix} credits"
    return f'{round(value)} credits'


def format_session_savings(
    stats: Stats, pricing: IndexedPricing | None, credit_tier: CreditTier | None, unit: str
) -> str:
    if unit == 'credits':
        if credit_tier is None:
            return 'unavailable'
        return format_credits(estimate_credit_savings(stats.cache_read, credit_tier))
    if pricing is None:
        return 'unavailable'
    saved = estimate_savings(stats.cache_read, stats.input, 0, pricing.tier)
    return format_usd(saved)


def aggregate_savings(sessions: Iterable[Stats]) -> AggregateSavings:
    saved_usd = 0.0
    saved_credits = 0.0
    unpriced = 0
    has_usd = False
    has_credit = False
    for stats in sessions:
        if resolve_display_unit(stats.provider) == 'credits':
            has_credit = True
            tier = resolve_credit_tier(stats.model_id)
            if tier is None:
                unpriced += 1
            else:
                saved_credits += estimate_credit_savings(stats.cache_read, tier)
            continue
        has_usd = True
        pricing = resolve_pricing(stats.model_id, stats.cost)
        if pricing is None:
            unpriced += 1
            continue
        saved_usd += estimate_savings(stats.cache_read, stats.input, 0, pricing.tier)
    return AggregateSavings(saved_usd, saved_credits, unpriced, has_usd, has_credit)


def format_aggregate_savings(aggregate: AggregateSavings) -> str | None:
    parts: list[str] = []
    if aggregate.saved_usd > 0:
        parts.append(format_usd(aggregate.saved_usd))
    if aggregate.saved_credits > 0:
        parts.append(format_credits(aggregate.saved_credits))
    if aggregate.unpriced_sessions > 0:
        if not parts:
            return f'unavailable ({aggregate.unpriced_sessions} unpriced)'
        parts.append(f'{aggregate.unpriced_sessions} unpriced')
        return ' + '.join(parts)
    if not parts:
        if aggregate.has_usd_sessions:
            parts.append(format_usd(0))
        if aggregate.has_credit_sessions:
            parts.append(format_credits(0))
    return ' + '.join(parts) if parts else None


def _stats_path(session_id: str) -> Path:
    return STATE_DIR / f'stats-{session_id}.json'


def _history_path(session_id: str) -> Path:
    return STATE_DIR / f'history-{session_id}.json'


def _write_json(path: Path, data: object) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix('.tmp')
        temp.write_text(json.dumps(data, indent=2), encoding='utf-8')
        temp.replace(path)
    except OSError:
        pass


def _read_json(path: Path) -> object | None:
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def load_stats(session_id: str) -> Stats | None:
    data = _read_json(_stats_path(session_id))
    return Stats.from_dict(data) if isinstance(data, dict) else None


def load_history(session_id: str) -> list[HistoryPoint]:
    data = _read_json(_history_path(session_id))
    if not isinstance(data, list):
        return []
    points = [HistoryPoint.from_dict(item) for item in data if isinstance(item, dict)]
    return [point for point in points if point is not None][-MAX_HISTORY_POINTS:]


def load_all_stats() -> list[Stats]:
    sessions: list[Stats] = []
    try:
        files = sorted(STATE_DIR.glob('stats-*.json'))
    except OSError:
        return sessions
    for path in files:
        data = _read_json(path)
        if isinstance(data, dict):
            sessions.append(Stats.from_dict(data))
    return sessions


def cleanup_old_sessions() -> None:
    try:
        if not STATE_DIR.exists():
            return
        cutoff = time.time() - MAX_SESSION_AGE_SECONDS
        for path in STATE_DIR.iterdir():
            if not path.name.endswith('.json'):
                continue
            if not (path.name.startswith('stats-') or path.name.startswith('history-')):
                continue
            try:
                if path.stat().st_mtime < cutoff:
                    path.unlink()
            except OSError:
                pass
    except OSError:
        pass


def maybe_cleanup_old_sessions() -> None:
    try:
        now = time.time()
        marker = CLEANUP_MARKER
        if marker.exists():
            try:
                last = int(marker.read_text(encoding='utf-8').strip()) / 1000
                if now - last < CLEANUP_INTERVAL_SECONDS:
                    return
            except (OSError, ValueError):
                pass
        cleanup_old_sessions()
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(str(int(now * 1000)), encoding='utf-8')
    except OSError:
        cleanup_old_sessions()


class _CacheCapability(AbstractCapability[None]):
    def __init__(self, plugin: 'DeepseekCache') -> None:
        self._plugin = plugin

    async def before_model_request(
        self, ctx: RunContext[None], request_context: ModelRequestContext
    ) -> ModelRequestContext:
        if self._plugin._is_main_run(ctx):
            self._plugin._before_request(ctx, request_context)
        return request_context

    async def after_model_request(
        self, ctx: RunContext[None], *, request_context: ModelRequestContext, response: ModelResponse
    ) -> ModelResponse:
        if self._plugin._is_main_run(ctx):
            await self._plugin._after_response(ctx, response)
        return response


class DeepseekCache(Plugin):
    """Track prompt cache hit rate, prefix breaks, and estimated savings for DeepSeek and MiMo."""

    def __init__(self, host, settings) -> None:
        super().__init__(host, settings)
        self._stats = Stats()
        self._history: list[HistoryPoint] = []
        self._last_hit_rate = 0.0
        self._session_id: str | None = None
        self._status = ''
        self._current_model: tuple[str | None, str | None] = (None, None)
        self._prefix_key: tuple[str, str] | None = None
        self._prev_prefix: list[bytes] | None = None
        self._prefix_breaks = 0

    def get_status_segments(self) -> Sequence[StatusSegment]:
        return (lambda: self._status,)

    def get_capabilities(self) -> Sequence[AgentCapability[None]]:
        return (_CacheCapability(self),)

    def get_commands(self) -> Sequence[Command]:
        return (
            Command(name='cache-stats', description='Cache hit rate statistics', handler=self._cache_stats_command),
            Command(name='cache-graph', description='Cache hit rate trend chart', handler=self._cache_graph_command),
            Command(name='cache-reset', description='Reset cache statistics', handler=self._cache_reset_command),
        )

    async def on_session_start(self, event: SessionStart) -> None:
        await anyio.to_thread.run_sync(maybe_cleanup_old_sessions)
        self._prefix_key = None
        self._prev_prefix = None
        self._prefix_breaks = 0
        session_id = self.host.session_id
        await anyio.to_thread.run_sync(self._select_session, session_id)
        self._update_status()

    async def on_session_end(self, event: SessionEnd) -> None:
        self._status = ''

    async def on_conversation_changed(self, event: ConversationChanged) -> None:
        await anyio.to_thread.run_sync(self._select_session, event.conversation_id)
        self._update_status()

    def _select_session(self, session_id: str | None) -> None:
        if not session_id or session_id == self._session_id:
            return
        self._session_id = session_id
        loaded = load_stats(session_id)
        if loaded is None:
            self._stats = Stats()
            self._history = []
        else:
            self._stats = loaded
            self._history = load_history(session_id)
        self._last_hit_rate = 0.0

    def _is_main_run(self, ctx: RunContext[None]) -> bool:
        session = self.host.session_id
        return ctx.conversation_id is None or session is None or ctx.conversation_id == session

    def _model_info(self, ctx: RunContext[None]) -> tuple[str, str]:
        return ctx.model.model_name, ctx.model.system

    def _update_status(self) -> None:
        if self._stats.turns == 0:
            self._status = ''
            return
        model_id = self._stats.model_id or self._current_model[0]
        provider = self._stats.provider or self._current_model[1]
        cache_optimized = model_id is not None and is_cache_optimized_model(model_id, provider or '')
        if self._stats.cache_read <= 0 and not cache_optimized:
            self._status = ''
            return
        rate = calc_hit_rate(self._stats.cache_read, self._stats.input, self._stats.cache_write)
        self._status = f'Cache {rate:.0f}%'

    def _before_request(self, ctx: RunContext[None], request_context: ModelRequestContext) -> None:
        if not self._is_main_run(ctx):
            return
        model_name, provider = self._model_info(ctx)
        if not is_cache_optimized_model(model_name, provider):
            return
        try:
            fingerprints = [
                hashlib.sha256(ModelMessagesTypeAdapter.dump_json([message])).digest()
                for message in request_context.messages
            ]
        except Exception:
            return
        key = (provider, model_name)
        if self._prefix_key != key:
            self._prefix_key = key
            self._prev_prefix = fingerprints
            return
        previous = self._prev_prefix
        if previous is not None and not (
            len(fingerprints) >= len(previous) and fingerprints[: len(previous)] == previous
        ):
            self._prefix_breaks += 1
        self._prev_prefix = fingerprints

    async def _after_response(self, ctx: RunContext[None], response: ModelResponse) -> None:
        if not self._is_main_run(ctx):
            return
        usage = response.usage
        model_name, provider = self._model_info(ctx)
        self._current_model = (model_name, provider)
        session_id = self.host.session_id or ctx.conversation_id
        if session_id and session_id != self._session_id:
            await anyio.to_thread.run_sync(self._select_session, session_id)
        if usage.unmeasured_requests:
            return
        cache_read = usage.cache_read_tokens
        cache_write = usage.cache_write_tokens
        cache_miss = max(0, usage.input_tokens - cache_read - cache_write)
        self._stats.cache_read += cache_read
        self._stats.input += cache_miss
        self._stats.cache_write += cache_write
        self._stats.turns += 1
        self._stats.model_id = model_name
        self._stats.provider = provider
        self._update_status()

        history_changed = False
        rate = calc_hit_rate(self._stats.cache_read, self._stats.input, self._stats.cache_write)
        if f'{rate:.2f}' != f'{self._last_hit_rate:.2f}':
            self._history.append(HistoryPoint(self._stats.turns, rate, int(time.time() * 1000)))
            if len(self._history) > MAX_HISTORY_POINTS:
                del self._history[: len(self._history) - MAX_HISTORY_POINTS]
            self._last_hit_rate = rate
            history_changed = True
        await anyio.to_thread.run_sync(self._persist, history_changed)

    def _persist(self, history_changed: bool) -> None:
        if not self._session_id:
            return
        _write_json(_stats_path(self._session_id), self._stats.to_dict())
        if history_changed:
            _write_json(_history_path(self._session_id), [point.to_dict() for point in self._history])

    async def _cache_stats_command(self, args: list[str]) -> str:
        aggregate = await anyio.to_thread.run_sync(self._aggregate_sessions)
        return self._format_stats(aggregate)

    async def _cache_graph_command(self, args: list[str]) -> str:
        return self._format_graph()

    async def _cache_reset_command(self, args: list[str]) -> str:
        self._stats = Stats()
        self._history = []
        self._last_hit_rate = 0.0
        self._prefix_key = None
        self._prev_prefix = None
        self._prefix_breaks = 0
        self._status = ''
        await anyio.to_thread.run_sync(self._delete_all_files)
        return 'Cache stats reset'

    def _aggregate_sessions(self) -> AggregateResult:
        sessions = load_all_stats()
        totals = Stats()
        for stats in sessions:
            totals.cache_read += stats.cache_read
            totals.input += stats.input
            totals.cache_write += stats.cache_write
            totals.turns += stats.turns
        return AggregateResult(totals, len(sessions), aggregate_savings(sessions))

    def _display_for(
        self, model_id: str | None, provider: str | None, cost: dict[str, float] | None = None
    ) -> tuple[IndexedPricing | None, CreditTier | None, str]:
        pricing = resolve_pricing(model_id, cost)
        credit_tier = resolve_credit_tier(model_id)
        return pricing, credit_tier, resolve_display_unit(provider)

    def _format_stats(self, aggregate: AggregateResult) -> str:
        current_model, current_provider = self._current_model
        model_id = self._stats.model_id or current_model
        provider = self._stats.provider or current_provider
        pricing, credit_tier, unit = self._display_for(model_id, provider, self._stats.cost)
        lines = ['⚡ This Session']
        lines.extend(self._stats_rows(self._stats, pricing, credit_tier, unit, None))
        if aggregate.session_count > 1:
            lines.append('')
            lines.append(f'─── All Sessions ({aggregate.session_count}) ───')
            lines.append('📊 Aggregate')
            lines.extend(
                self._stats_rows(
                    aggregate.stats,
                    None,
                    None,
                    'usd',
                    format_aggregate_savings(aggregate.savings),
                )
            )
        lines.append('')
        if self._prefix_breaks > 0:
            lines.append(f'  {"Prefix breaks".ljust(18)} {self._prefix_breaks}')
        if pricing is not None and pricing.note:
            lines.append(f'  {pricing.note}')
        return '\n'.join(lines)

    def _stats_rows(
        self,
        stats: Stats,
        pricing: IndexedPricing | None,
        credit_tier: CreditTier | None,
        unit: str,
        savings_text: str | None,
    ) -> list[str]:
        hit_rate = calc_hit_rate(stats.cache_read, stats.input, stats.cache_write)
        savings = (
            format_session_savings(stats, pricing, credit_tier, unit) if savings_text is None else savings_text
        )
        rows = [
            f'  {"Hit rate".ljust(18)} {hit_rate:.1f}%',
            f'  {"Cache hits".ljust(18)} {stats.cache_read:,} tokens',
        ]
        if stats.cache_write > 0:
            rows.append(f'  {"Cache writes".ljust(18)} {stats.cache_write:,} tokens')
        rows.append(f'  {"Cache misses".ljust(18)} {stats.input:,} tokens')
        rows.append(f'  {"Turns".ljust(18)} {stats.turns}')
        if savings is not None:
            rows.append(f'  {"Est. savings".ljust(18)} {savings}')
        return rows

    def _format_graph(self) -> str:
        history = self._history
        if len(history) < 2:
            return '\n'.join(
                [
                    '⚡ Cache Hit Rate Trend',
                    'Need 2+ turns with cache data for a trend',
                    'Keep chatting and try again',
                ]
            )
        rates = [point.hit_rate for point in history]
        max_rate = max(max(rates), 1)
        min_rate = min(min(rates), 0)
        value_range = max_rate - min_rate or 1
        chart_height = 8
        step = max(1, len(history) // 44)
        data = history[::step][-44:]
        chart_width = len(data)
        chart: list[str] = []
        for row in range(chart_height, -1, -1):
            threshold = min_rate + value_range * (row / chart_height)
            if row == chart_height:
                line = f'{max_rate:.0f}%'.rjust(4)
            elif row == 0:
                line = f'{min_rate:.0f}%'.rjust(4)
            else:
                line = '    '
            line += ''.join('█' if point.hit_rate >= threshold else ' ' for point in data)
            chart.append(line)
        chart.append('    ' + '─' * chart_width)
        first = str(data[0].turn)
        last = str(data[-1].turn)
        mid = str(data[len(data) // 2].turn) if len(data) > 2 else ''
        x_chars = [' '] * chart_width
        for index, char in enumerate(first[:chart_width]):
            x_chars[index] = char
        if mid:
            start = (chart_width - len(mid)) // 2
            for index, char in enumerate(mid):
                position = start + index
                if 0 <= position < chart_width:
                    x_chars[position] = char
        for index, char in enumerate(last):
            position = chart_width - len(last) + index
            if 0 <= position < chart_width:
                x_chars[position] = char
        chart.append('    ' + ''.join(x_chars))
        chart.append('    Turn →')
        return '\n'.join(
            [f'⚡ Cache Hit Rate Trend ({len(history)} points)', '', *[f'  {line}' for line in chart]]
        )

    def _delete_all_files(self) -> None:
        try:
            if STATE_DIR.exists():
                for path in STATE_DIR.iterdir():
                    if (
                        path.name.endswith('.json')
                        and (path.name.startswith('stats-') or path.name.startswith('history-'))
                    ):
                        path.unlink(missing_ok=True)
            SUMMARY_CACHE_FILE.unlink(missing_ok=True)
        except OSError:
            pass
