"""Anthropic (Claude) adapter: Messages API streaming with tool use.

Notes for current models (Opus 5.5 / Sonnet 5.5):
- Thinking is adaptive and always on; we omit the ``thinking`` parameter and control depth with ``effort``.
- Thinking blocks must be replayed unchanged, so each assistant turn's raw content is kept in
  ``provider_state`` and sent back verbatim.
- Server-side refusal fallbacks (``fallbacks="default"``) are enabled so a safety-classifier refusal
  is retried on a fallback model instead of ending the analysis.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from datetime import datetime
from typing import TYPE_CHECKING

from adsci.llm.base import AccessDenied, AuthError, ProviderError, ProviderUnavailable, RateLimitError
from adsci.llm.types import (
    Message,
    ModelInfo,
    StreamEvent,
    TextDelta,
    TextPart,
    ToolCallEvent,
    ToolCallPart,
    ToolResultPart,
    ToolSpec,
    TurnEnd,
    Usage,
)

if TYPE_CHECKING:
    import anthropic

# The ``anthropic`` SDK takes about half a second to import, so it is imported where a client is built or an
# error is mapped, never at module level: app startup must not pay for it before the first model call.

PROVIDER = "anthropic"
# USD per million tokens (input, output).
PRICES: dict[str, tuple[float, float]] = {
    "claude-opus-5-5": (4.0, 20.0),
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-fable-5-2": (8.0, 40.0),
}
FALLBACK_BETA = "server-side-fallback-2026-07-01"
BINDING_BETA = "thinking-binding-controls-2026-08-01"
DEFAULT_BASE_URL = "https://api.anthropic.com"


def _family(model_id: str) -> str:
    if model_id.startswith("claude-opus"):
        return "opus"
    if model_id.startswith("claude-sonnet"):
        return "sonnet"
    return "other"


def to_anthropic_messages(messages: list[Message]) -> list[dict]:
    out: list[dict] = []
    for m in messages:
        state = m.provider_state
        if m.role == "assistant" and state and state.get("provider") == PROVIDER:
            out.append({"role": "assistant", "content": state["content"]})
            continue
        results = [
            {"type": "tool_result", "tool_use_id": p.tool_call_id, "content": p.content, "is_error": p.is_error}
            for p in m.parts
            if isinstance(p, ToolResultPart)
        ]
        others: list[dict] = []
        for p in m.parts:
            if isinstance(p, TextPart) and p.text:
                others.append({"type": "text", "text": p.text})
            elif isinstance(p, ToolCallPart):
                others.append({"type": "tool_use", "id": p.id, "name": p.name, "input": p.arguments})
        # Tool results must come first in a user turn.
        out.append({"role": m.role, "content": results + others})
    return out


# Prompt caching: writing the cache costs 1.25x the input price (5-minute TTL) and a cache hit costs 0.1x.
CACHE_WRITE_MULTIPLIER = 1.25
CACHE_READ_MULTIPLIER = 0.1
_EPHEMERAL = {"type": "ephemeral"}


def _cached_tokens(usage) -> tuple[int, int]:
    """(cache_read, cache_write) token counts; missing or None in older responses and test fixtures."""
    return int(getattr(usage, "cache_read_input_tokens", 0) or 0), int(getattr(usage, "cache_creation_input_tokens", 0) or 0)


def _cost(model: str, usage) -> float | None:
    price = PRICES.get(model)
    if price is None:
        return None
    read, write = _cached_tokens(usage)
    # ``input_tokens`` excludes cached tokens, which are billed at their own rates.
    input_cost = (usage.input_tokens + read * CACHE_READ_MULTIPLIER + write * CACHE_WRITE_MULTIPLIER) * price[0]
    return input_cost / 1e6 + usage.output_tokens * price[1] / 1e6


def with_cache_breakpoints(system: str, tools: list[dict], messages: list[dict]) -> tuple[list[dict], list[dict], list[dict]]:
    """Mark the stable prefix (system prompt, tool definitions) and the conversation so far as cacheable.

    The agent loop re-sends the same system prompt (with the data schema), every tool definition and a growing
    history on each step, so caching cuts both latency and input cost on every step after the first. The
    conversation breakpoint sits on the last block of the last message, so the cached prefix moves forward each
    step. Three of the four allowed breakpoints are used. Inputs are not mutated.
    """
    system_blocks = [{"type": "text", "text": system, "cache_control": _EPHEMERAL}] if system else []
    tools = [dict(t) for t in tools]
    if tools:
        tools[-1]["cache_control"] = _EPHEMERAL
    messages = list(messages)
    if messages and messages[-1]["content"]:
        last = dict(messages[-1])
        content = [dict(b) for b in last["content"]]
        content[-1]["cache_control"] = _EPHEMERAL
        last["content"] = content
        messages[-1] = last
    return system_blocks, tools, messages


def _map_error(e: Exception) -> ProviderError:
    import anthropic

    msg = getattr(e, "message", None) or str(e)
    if isinstance(e, anthropic.AuthenticationError):
        return AuthError(f"Anthropic rejected the API key: {msg}", PROVIDER)
    if isinstance(e, anthropic.PermissionDeniedError):
        return AccessDenied(f"This Anthropic key can't use that model: {msg}", PROVIDER)
    if isinstance(e, anthropic.RateLimitError):
        return RateLimitError(f"Anthropic rate limit reached: {msg}", PROVIDER)
    if isinstance(e, anthropic.NotFoundError):
        return ProviderError(f"Model not found on Anthropic: {msg}", PROVIDER, user_action="switch_model")
    # An error event mid-stream arrives on a 200 response, so its type is only in the body.
    body = getattr(e, "body", None)
    err = body.get("error") if isinstance(body, dict) else None
    err_type = err.get("type") if isinstance(err, dict) else None
    if (isinstance(e, anthropic.APIStatusError) and e.status_code == 529) or err_type == "overloaded_error":
        return ProviderUnavailable(f"Anthropic is overloaded right now: {msg}", PROVIDER)
    if isinstance(e, anthropic.InternalServerError | anthropic.APIConnectionError) or err_type == "api_error" or (
        isinstance(e, anthropic.APIStatusError) and e.status_code >= 500
    ):
        return ProviderUnavailable(f"Anthropic is unavailable: {msg}", PROVIDER)
    if isinstance(e, anthropic.APIStatusError):
        return ProviderError(f"Anthropic API error ({e.status_code}): {msg}", PROVIDER)
    return ProviderUnavailable(f"Anthropic request failed: {msg}", PROVIDER)


class AnthropicAdapter:
    provider = PROVIDER

    def __init__(
        self,
        api_key: str,
        client: anthropic.AsyncAnthropic | None = None,
        effort: str = "high",
        base_url: str = DEFAULT_BASE_URL,
    ) -> None:
        import anthropic

        # base_url is explicit so an ambient ANTHROPIC_BASE_URL (e.g. a developer proxy) is never used silently.
        self.client = client or anthropic.AsyncAnthropic(api_key=api_key, base_url=base_url, max_retries=2)
        self.effort = effort

    async def stream(
        self, *, model: str, system: str, messages: list[Message], tools: list[ToolSpec], max_tokens: int = 32000
    ) -> AsyncIterator[StreamEvent]:
        import anthropic

        tool_defs = [{"name": t.name, "description": t.description, "input_schema": t.parameters} for t in tools]
        system_blocks, tool_defs, wire_messages = with_cache_breakpoints(system, tool_defs, to_anthropic_messages(messages))
        kwargs: dict = {
            "model": model,
            "max_tokens": max_tokens,
            "system": system_blocks,
            "messages": wire_messages,
            "output_config": {"effort": self.effort},
            # A changed history (new data source in the system prompt, model switch, compaction) invalidates
            # later thinking blocks; drop them instead of failing the request.
            "thinking": {"type": "adaptive", "block_binding": {"prefix_mismatch_behavior": "drop_block"}},
            "betas": [FALLBACK_BETA, BINDING_BETA],
            "fallbacks": "default",
        }
        if tool_defs:
            kwargs["tools"] = tool_defs
        try:
            async with self.client.beta.messages.stream(**kwargs) as stream:
                async for event in stream:
                    if event.type == "text" and event.text:
                        yield TextDelta(text=event.text)
                final = await stream.get_final_message()
        except anthropic.APIError as e:
            raise _map_error(e) from None

        for block in final.content:
            if block.type == "tool_use":
                args = block.input if isinstance(block.input, dict) else json.loads(block.input or "{}")
                yield ToolCallEvent(call=ToolCallPart(id=block.id, name=block.name, arguments=args))
        stop = final.stop_reason
        stop_reason = (
            "tool_use" if stop == "tool_use" else "max_tokens" if stop == "max_tokens"
            else "refusal" if stop == "refusal" else "end_turn"
        )
        yield TurnEnd(
            stop_reason=stop_reason,
            usage=Usage(
                input_tokens=final.usage.input_tokens,
                output_tokens=final.usage.output_tokens,
                cache_read_tokens=_cached_tokens(final.usage)[0],
                cache_write_tokens=_cached_tokens(final.usage)[1],
                cost_usd=_cost(final.model or model, final.usage),
                billed_to="api_key",
            ),
            provider_state={
                "provider": PROVIDER,
                "model": final.model,
                "content": [b.model_dump(mode="json", exclude_none=True) for b in final.content],
            },
        )

    async def list_models(self) -> list[ModelInfo]:
        import anthropic

        try:
            page = await self.client.models.list(limit=100)
            models = [m async for m in page]
        except anthropic.APIError as e:
            raise _map_error(e) from None
        return [
            ModelInfo(
                id=m.id,
                provider=PROVIDER,
                family=_family(m.id),
                display_name=m.display_name,
                created=m.created_at if isinstance(m.created_at, datetime) else None,
            )
            for m in models
        ]

    async def complete_json(self, *, model: str, system: str, prompt: str, schema: dict) -> dict:
        import anthropic

        try:
            msg = await self.client.messages.create(
                model=model,
                max_tokens=8000,
                system=system,
                messages=[{"role": "user", "content": prompt}],
                output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}},
            )
        except anthropic.APIError as e:
            raise _map_error(e) from None
        text = "".join(b.text for b in msg.content if b.type == "text")
        return json.loads(text)
