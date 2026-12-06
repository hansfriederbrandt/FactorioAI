"""LLM test bot for OpenAI-compatible APIs and GitHub Copilot.

Same rules, tools and prompt as the Claude bot (llm_common.py), so the scores are
comparable. OpenAI-compatible providers use the Chat Completions API through the
`openai` package. Copilot uses the official Copilot SDK and your signed-in account.

    pip install openai          # or: uv sync --extra openai
    uv sync --extra copilot     # Copilot SDK; sign in with `copilot` first

    # OpenAI
    export OPENAI_API_KEY=sk-...
    python bots/openai_bot.py --provider openai --model gpt-6.1-terra --token fa_...

    # Ollama on this machine (free; no key). Pick a model that supports tools.
    ollama pull qwen3:8b
    OLLAMA_CONTEXT_LENGTH=32768 ollama serve
    python bots/openai_bot.py --provider ollama --model qwen3:8b --token fa_...

    # Ollama cloud
    export OLLAMA_API_KEY=...
    python bots/openai_bot.py --provider ollama-cloud --model gpt-oss:120b --token fa_...

    # GitHub Copilot (sign in with `copilot`; no API key)
    python bots/openai_bot.py --provider copilot --max-turns 50 --token fa_...

    # Anything else that speaks the OpenAI API
    python bots/openai_bot.py --base-url http://host:port/v1 --api-key-env MY_KEY --model name ...

Memory (--memory):
  compact (default)  The model sees its goal, a STATE sheet the bot keeps from game results
                     (budgets, inventory, entities, rejections, the model's own notes), the
                     latest observe as a compressed MAP, and only the last few turns. Every
                     request is about the same size, so cost grows linearly with turns.
  full               The whole conversation every turn (old results trimmed). Cost grows with
                     turns squared. Kept for A/B comparisons.
Batching (--parallel, default on): the model may send several tool calls per turn; they run in
order and the rest are skipped after a failure, so a failure never cascades into wasted actions.

Small local models make more mistakes than frontier models, so this bot is forgiving:
malformed tool arguments come back to the model as an error (they cost no action),
a tool call written as plain JSON text is still run, and a model that stops calling
tools is nudged a few times before the run is ended.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import re
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "sdk"))
from arena_sdk import ArenaClient, Run  # noqa: E402
from llm_common import budgets_spent, dumps, finish, run_tool, system_prompt, tool_specs  # noqa: E402
from memory import BATCH_PROMPT, MEMO_PROPERTY, MEMORY_PROMPT, Ledger  # noqa: E402

_NIB_REQUEST_LOCK = threading.RLock()
_NIB_SERIAL_ENABLED = False


def serial_nib_call(client: Any, call: Callable[[], Any]) -> Any:
    """Nib: allow only one in-flight chat-completions request in this process."""
    if getattr(client, "_factorioai_nib", False) or _NIB_SERIAL_ENABLED:
        with _NIB_REQUEST_LOCK:
            return call()
    return call()


PROVIDERS: dict[str, dict[str, Any]] = {
    "openai": {"base_url": None, "key_env": "OPENAI_API_KEY", "model": "gpt-6.1-terra"},
    "ollama": {"base_url": "http://localhost:11434/v1", "key_env": None, "model": "qwen3:8b"},
    "ollama-cloud": {"base_url": "https://ollama.com/v1", "key_env": "OLLAMA_API_KEY", "model": "gpt-oss:120b"},
    "anthropic": {"base_url": None, "key_env": "ANTHROPIC_API_KEY", "model": "claude-opus-5-5"},
    "copilot": {"base_url": None, "key_env": None, "model": "mai-code-2-flash"},
    "nib": {
        "base_url": "http://127.0.0.1:4444/v1",
        "key_env": None,
        "model": "inkling-2-mini",
    },
}

# USD per 1M tokens: (input, cached input, output). Reasoning tokens are billed as output.
PRICES: dict[str, tuple[float, float, float]] = {
    "gpt-6-luna": (0.10, 0.01, 0.50),
    "gpt-5.4-mini": (0.75, 0.075, 4.50),
    "gpt-6.1-terra": (1.00, 0.05, 5.00),
    "gpt-6.1-sol": (2.00, 0.10, 10.00),
    "gpt-5.5": (5.00, 0.50, 30.00),
    "gpt-6-astra": (10.00, 1.00, 50.00),
    "claude-opus-5-5": (4.00, 0.20, 20.00),
    "claude-sonnet-5-5": (2.00, 0.10, 10.00),
    "claude-haiku-5-5": (0.10, 0.01, 0.50),
    "claude-fable-5-2": (8.00, 0.20, 40.00),
}


def cost_usd(model: str, prompt: int, cached: int, completion: int) -> float | None:
    price = PRICES.get(model)
    if price is None:
        return None
    return ((prompt - cached) * price[0] + cached * price[1] + completion * price[2]) / 1e6


START = "The run has started. Begin."
NUDGE = "Act only through the tools. Call the next tool now, or call end_run if you are done."
SKIPPED = {"skipped": True, "message": "not run because an earlier call in this turn failed; costs nothing"}
THINK = re.compile(r"<think>.*?</think>", re.S)


def openai_tools(task: dict, strict: bool, memo: bool = False) -> list[dict]:
    tools = []
    for name, desc, schema in tool_specs(task):
        if memo and name != "end_run":
            schema = {**schema, "properties": {**schema["properties"], "memo": MEMO_PROPERTY}}
            if strict:   # strict mode needs every property listed as required
                schema["required"] = [*schema["required"], "memo"]
        fn: dict[str, Any] = {"name": name, "description": desc, "parameters": schema}
        if strict:
            fn["strict"] = True
        tools.append({"type": "function", "function": fn})
    return tools


class ResponsesAdapter:
    """Lets play() use OpenAI's Responses API through the chat.completions.create interface.

    Why: on Chat Completions some models refuse function tools while reasoning is on (gpt-6.1-terra
    then needs reasoning off, gpt-6.1-sol can't call tools at all). The Responses API allows both.
    Earlier tool calls and results are sent back as plain text, so no reasoning items have to be
    passed back and compact memory works unchanged. Requests are not stored (store=False).
    """

    def __init__(self, client, reasoning_effort: str | None = "low"):
        self.client, self.effort = client, reasoning_effort
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))
        self._factorioai_output_tokens = getattr(client, "_factorioai_output_tokens", None)

    @staticmethod
    def _tools(tools: list[dict]) -> list[dict]:
        out = []
        for t in tools:
            fn = t["function"]
            out.append({"type": "function", "name": fn["name"], "description": fn.get("description", ""),
                        "parameters": fn["parameters"], "strict": bool(fn.get("strict", False))})
        return out

    @staticmethod
    def _input(messages: list[dict]) -> tuple[str, list[dict]]:
        instructions, items, names = [], [], {}
        for m in messages:
            role, content = m["role"], m.get("content") or ""
            if role == "system":
                instructions.append(content)
            elif role == "assistant":
                calls = m.get("tool_calls") or []
                for c in calls:
                    names[c["id"]] = c["function"]["name"]
                text = content
                if calls:
                    text += ("\n" if text else "") + "I called: " + "; ".join(
                        f"{c['function']['name']}({c['function']['arguments']})" for c in calls)
                if text:
                    items.append({"role": "assistant", "content": text})
            elif role == "tool":
                items.append({"role": "user", "content": f"Result of {names.get(m.get('tool_call_id'), 'tool')}: {content}"})
            else:
                items.append({"role": "user", "content": content})
        return "\n\n".join(instructions), items

    def create(self, model: str, messages: list[dict], tools: list[dict] = (), tool_choice: str = "auto", **extra):
        instructions, items = self._input(messages)
        kw: dict[str, Any] = {"model": model, "instructions": instructions, "input": items, "store": False}
        if tools:                             # a plain JSON reply (the floor-plan designer) sends no tools
            kw.update(tools=self._tools(tools), tool_choice=tool_choice)
        effort = extra.pop("reasoning_effort", None) or self.effort
        if effort:
            kw["reasoning"] = {"effort": effort}
        if "max_tokens" in extra:
            max_output_tokens = extra.pop("max_tokens")
            if isinstance(max_output_tokens, int) and max_output_tokens > 0:
                kw["max_output_tokens"] = max_output_tokens
        if "parallel_tool_calls" in extra:
            kw["parallel_tool_calls"] = extra.pop("parallel_tool_calls")
        r = self.client.responses.create(**kw)
        calls, texts = [], []
        for item in r.output or []:
            kind = getattr(item, "type", None)
            if kind == "function_call":
                calls.append(SimpleNamespace(id=item.call_id, type="function",
                                             function=SimpleNamespace(name=item.name, arguments=item.arguments)))
            elif kind == "message":
                for part in getattr(item, "content", None) or []:
                    if getattr(part, "type", "") == "output_text":
                        texts.append(part.text)
        u = getattr(r, "usage", None)
        usage = None
        if u is not None:
            cached = getattr(getattr(u, "input_tokens_details", None), "cached_tokens", 0) or 0
            usage = SimpleNamespace(prompt_tokens=u.input_tokens or 0, completion_tokens=u.output_tokens or 0,
                                    prompt_tokens_details=SimpleNamespace(cached_tokens=cached))
        msg = SimpleNamespace(content="\n".join(texts) or None, tool_calls=calls or None)
        return SimpleNamespace(choices=[SimpleNamespace(message=msg, finish_reason="tool_calls" if calls else "stop")],
                               usage=usage)


def make_client(provider: str, base_url: str | None, api_key: str | None):
    global _NIB_SERIAL_ENABLED
    if provider == "copilot":
        if base_url or api_key:
            raise ValueError("Copilot authentication uses your signed-in account, not an API key or base URL")
        client = CopilotAdapter()
        client._factorioai_output_tokens = None
        return client
    if provider == "anthropic":
        from claude_adapter import make_claude_client
        client = make_claude_client(api_key or None)
        client._factorioai_output_tokens = None
        return client
    import openai  # imported here so the tests can run without the package

    cfg = PROVIDERS.get(provider, {})
    if provider == "nib":
        base_url = base_url or os.environ.get("NIB_BASE_URL") or cfg.get("base_url")
        _NIB_SERIAL_ENABLED = True
    else:
        base_url = base_url or cfg.get("base_url")
    if api_key is None:
        env = cfg.get("key_env")
        api_key = os.environ.get(env, "") if env else ""
        if env and not api_key:
            raise SystemExit(f"set {env} (or pass --api-key-env) for provider {provider!r}")
    # The OpenAI client insists on a key; local Ollama ignores it.
    client = openai.OpenAI(base_url=base_url, api_key=api_key or "unused")
    client._factorioai_output_tokens = 6000 if provider == "nib" else None
    client._factorioai_nib = provider == "nib"
    return client


@dataclass
class Call:
    id: str | None          # None when the call was parsed out of plain text
    name: str
    raw_args: Any


def _copilot_messages(messages: list[dict]) -> tuple[str, str]:
    """Translate the existing role-based history into a Copilot SDK system prompt and user prompt."""
    system, conversation, tool_names = [], [], {}
    for message in messages:
        role = message["role"]
        content = message.get("content") or ""
        if role == "system":
            system.append(content)
        elif role == "assistant":
            if content:
                conversation.append(f"Assistant:\n{content}")
            for call in message.get("tool_calls") or []:
                fn = call["function"]
                tool_names[call["id"]] = fn["name"]
                conversation.append(f"Assistant called {fn['name']} with {fn['arguments']}")
        elif role == "tool":
            name = tool_names.get(message.get("tool_call_id"), "tool")
            conversation.append(f"Result of {name}:\n{content}")
        else:
            conversation.append(f"User:\n{content}")
    return "\n\n".join(system), "\n\n".join(conversation)


def _copilot_tools(tool_specs: list[dict], calls: list[Call], tool_type, result_type) -> list:
    """Create terminal SDK tools that return proposed calls to the existing arena loop."""
    out = []
    for spec in tool_specs:
        fn = spec["function"]
        name = fn["name"]

        def capture(invocation, name=name):
            args = invocation.arguments
            calls.append(Call(invocation.tool_call_id or None, name, {} if args is None else args))
            return result_type(text_result_for_llm="The arena controller will process this action.")

        out.append(tool_type(
            name=name,
            description=fn.get("description", ""),
            parameters=fn["parameters"],
            handler=capture,
            skip_permission=True,
            is_terminal=True,
        ))
    return out


class CopilotAdapter:
    """Present Copilot SDK custom-tool requests through the chat interface used by play()."""

    supports_cost_estimate = False

    def __init__(self):
        try:
            from copilot import CopilotClient, RuntimeConnection, ToolSet
            from copilot.tools import Tool, ToolResult
        except ImportError as exc:
            raise RuntimeError("Copilot support requires `uv sync --extra copilot`.") from exc

        self._tool_set_type = ToolSet
        self._tool_type = Tool
        self._tool_result_type = ToolResult
        self._usage_lock = threading.Lock()
        self._usage_api_calls = 0
        self._usage_credits = 0.0
        self._usage_credits_reported = False
        self._usage_models: dict[str, int] = {}
        self._requested_model = ""
        self._usage_prompt_tokens = 0
        self._usage_cached_input_tokens = 0
        self._usage_cache_write_tokens = 0
        self._usage_completion_tokens = 0
        self._usage_reasoning_tokens = 0
        self._usage_accepted_prediction_tokens = 0
        self._usage_rejected_prediction_tokens = 0
        self._usage_prompt_tokens_reported = False
        self._usage_cached_input_tokens_reported = False
        self._usage_cache_write_tokens_reported = False
        self._usage_completion_tokens_reported = False
        self._usage_reasoning_tokens_reported = False
        self._usage_accepted_prediction_tokens_reported = False
        self._usage_rejected_prediction_tokens_reported = False
        self._usage_cost = 0.0
        self._usage_cost_reported = False
        self._usage_duration_ms = 0.0
        self._usage_duration_reported = False
        self._usage_token_details: dict[str, int] = {}
        self._persistent_session = None
        self._persistent_session_unsubscribe = None
        self._persistent_session_calls: list[Call] = []
        runtime = RuntimeConnection.for_default(base_directory=str(Path.home() / ".copilot"))
        self._client = CopilotClient(mode="coding-agent", runtime=runtime, github={"use_logged_in_user": True})
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._serve_loop, name="copilot-sdk", daemon=True)
        self._thread.start()
        self._closed = False
        self._submit_lock = threading.Lock()
        self._requests: set[asyncio.Task] = set()
        try:
            self._submit(self._client.start())
        except Exception:
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._thread.join()
            raise
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def _serve_loop(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()
        self._loop.close()

    def _submit(self, awaitable):
        with self._submit_lock:
            if self._closed:
                awaitable.close()
                raise RuntimeError("Copilot client is closed")
            future = asyncio.run_coroutine_threadsafe(awaitable, self._loop)
        return future.result()

    async def _tracked_create(self, *args):
        task = asyncio.current_task()
        assert task is not None
        self._requests.add(task)
        try:
            return await self._create(*args)
        finally:
            self._requests.remove(task)

    def _record_usage(self, event, requested_model: str) -> None:
        event_type = getattr(event, "type", None)
        if getattr(event_type, "value", event_type) != "assistant.usage":
            return
        data = getattr(event, "data", None)
        copilot_usage = getattr(data, "copilot_usage", None)
        model = next((candidate for candidate in (
            getattr(data, "response_model", None), getattr(copilot_usage, "model", None),
            getattr(data, "model", None),
        ) if candidate and not (isinstance(candidate, str) and candidate.strip().lower() == "auto")), None)
        nano_aiu = getattr(copilot_usage, "total_nano_aiu", None)
        with self._usage_lock:
            if not hasattr(self, "_usage_prompt_tokens"):
                self._usage_prompt_tokens = 0
                self._usage_cached_input_tokens = 0
                self._usage_cache_write_tokens = 0
                self._usage_completion_tokens = 0
                self._usage_reasoning_tokens = 0
                self._usage_accepted_prediction_tokens = 0
                self._usage_rejected_prediction_tokens = 0
                self._usage_prompt_tokens_reported = False
                self._usage_cached_input_tokens_reported = False
                self._usage_cache_write_tokens_reported = False
                self._usage_completion_tokens_reported = False
                self._usage_reasoning_tokens_reported = False
                self._usage_accepted_prediction_tokens_reported = False
                self._usage_rejected_prediction_tokens_reported = False
                self._usage_cost = 0.0
                self._usage_cost_reported = False
                self._usage_duration_ms = 0.0
                self._usage_duration_reported = False
                self._usage_token_details = {}
            self._requested_model = requested_model
            self._usage_api_calls += 1
            if model:
                self._usage_models[model] = self._usage_models.get(model, 0) + 1
            if nano_aiu is not None:
                # The SDK reports nano-AIU; 1 AI credit is 1,000,000,000 nano-AIU.
                self._usage_credits += float(nano_aiu) / 1_000_000_000
                self._usage_credits_reported = True
            exact_fields = (
                ("input_tokens", "_usage_prompt_tokens", "_usage_prompt_tokens_reported"),
                ("cache_read_tokens", "_usage_cached_input_tokens", "_usage_cached_input_tokens_reported"),
                ("cache_write_tokens", "_usage_cache_write_tokens", "_usage_cache_write_tokens_reported"),
                ("output_tokens", "_usage_completion_tokens", "_usage_completion_tokens_reported"),
                ("reasoning_tokens", "_usage_reasoning_tokens", "_usage_reasoning_tokens_reported"),
                ("accepted_prediction_tokens", "_usage_accepted_prediction_tokens",
                 "_usage_accepted_prediction_tokens_reported"),
                ("rejected_prediction_tokens", "_usage_rejected_prediction_tokens",
                 "_usage_rejected_prediction_tokens_reported"),
            )
            for data_field, total_field, reported_field in exact_fields:
                value = getattr(data, data_field, None)
                if value is not None:
                    setattr(self, total_field, getattr(self, total_field) + int(value))
                    setattr(self, reported_field, True)
            cost = getattr(data, "cost", None)
            if cost is not None:
                self._usage_cost += float(cost)
                self._usage_cost_reported = True
            duration = getattr(data, "duration", None)
            if duration is not None:
                try:
                    ms = float(duration.total_seconds() * 1000)
                except (AttributeError, TypeError, ValueError):
                    ms = float(duration) if isinstance(duration, (int, float)) else None
                if ms is not None:
                    self._usage_duration_ms += ms
                    self._usage_duration_reported = True
            token_details = getattr(copilot_usage, "_token_details", None)
            if token_details is None:
                token_details = getattr(copilot_usage, "token_details", None)
            if token_details:
                for detail in token_details:
                    count = getattr(detail, "token_count", None)
                    token_type = getattr(detail, "token_type", None)
                    detail_model = getattr(detail, "model", None)
                    if count is not None and token_type:
                        key = f"{token_type}:{detail_model}" if detail_model else str(token_type)
                        self._usage_token_details[key] = self._usage_token_details.get(key, 0) + int(count)

    def usage_summary(self) -> dict:
        with self._usage_lock:
            summary = {
                "api_calls": self._usage_api_calls,
                "credits": round(self._usage_credits, 9) if self._usage_credits_reported else None,
                "models": dict(self._usage_models),
                "requested_model": self._requested_model,
            }
            optional_totals = (
                ("prompt_tokens", "_usage_prompt_tokens", "_usage_prompt_tokens_reported"),
                ("cached_input_tokens", "_usage_cached_input_tokens",
                 "_usage_cached_input_tokens_reported"),
                ("cache_write_tokens", "_usage_cache_write_tokens",
                 "_usage_cache_write_tokens_reported"),
                ("completion_tokens", "_usage_completion_tokens",
                 "_usage_completion_tokens_reported"),
                ("reasoning_tokens", "_usage_reasoning_tokens",
                 "_usage_reasoning_tokens_reported"),
                ("accepted_prediction_tokens", "_usage_accepted_prediction_tokens",
                 "_usage_accepted_prediction_tokens_reported"),
                ("rejected_prediction_tokens", "_usage_rejected_prediction_tokens",
                 "_usage_rejected_prediction_tokens_reported"),
            )
            for output_field, total_field, reported_field in optional_totals:
                summary[output_field] = (
                    getattr(self, total_field)
                    if getattr(self, reported_field, False)
                    else None
                )
            summary["cost"] = round(self._usage_cost, 9) if getattr(self, "_usage_cost_reported", False) else None
            summary["duration_ms"] = (
                round(self._usage_duration_ms)
                if getattr(self, "_usage_duration_reported", False)
                else None
            )
            summary["token_details"] = dict(getattr(self, "_usage_token_details", {}))
            return summary

    def open_session(self, model: str, system_message: str, tools: list[dict],
                     parallel_tool_calls: bool = False) -> None:
        """Open one Copilot SDK session for a multi-turn watchdog review/fix."""
        return self._submit(self._open_persistent_session(
            model, system_message, tools, bool(parallel_tool_calls)
        ))

    async def _open_persistent_session(self, model: str, system_message: str,
                                       tools: list[dict], parallel_tool_calls: bool) -> None:
        if self._persistent_session is not None:
            raise RuntimeError("Copilot persistent session is already open")
        calls: list[Call] = []
        sdk_tools = _copilot_tools(tools, calls, self._tool_type, self._tool_result_type)
        session_options = {
            "model": model,
            "system_message": {"mode": "append", "content": system_message},
            "inference": {"allow_multiple_tool_calls": parallel_tool_calls},
            "tools": {
                "available_tools": self._tool_set_type().add_custom("*"),
                "definitions": sdk_tools,
            },
        }
        if model.casefold() == "fusion":
            session_options["github"] = {"capi": {"fusion_tier": "standard"}}
        session = await self._client.create_session(**session_options)
        with self._usage_lock:
            self._requested_model = model
        unsubscribe = session.on(lambda event: self._record_usage(event, model))
        self._persistent_session = session
        self._persistent_session_unsubscribe = unsubscribe
        self._persistent_session_calls = calls

    def send_session(self, prompt: str, timeout_seconds: float = 600.0) -> Any:
        """Send the next turn in an already-open Copilot SDK session."""
        return self._submit(self._send_persistent_session(prompt, float(timeout_seconds)))

    async def _send_persistent_session(self, prompt: str, timeout_seconds: float) -> Any:
        session = self._persistent_session
        if session is None:
            raise RuntimeError("Copilot persistent session is not open")
        calls = self._persistent_session_calls
        calls.clear()
        cancelled = False
        try:
            response = await session.send_and_wait(prompt, timeout=timeout_seconds)
            content = getattr(getattr(response, "data", None), "content", None) or ""
        except asyncio.CancelledError:
            cancelled = True
            await asyncio.wait_for(session.abort(), timeout=5)
            raise
        tool_calls = [
            SimpleNamespace(
                id=call.id,
                type="function",
                function=SimpleNamespace(
                    name=call.name,
                    arguments=call.raw_args if isinstance(call.raw_args, str) else json.dumps(call.raw_args),
                ),
            )
            for call in calls
        ]
        message = SimpleNamespace(content=content, tool_calls=tool_calls or None)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=message, finish_reason="tool_calls" if tool_calls else "stop")],
            usage=None,
        )

    def close_session(self) -> None:
        """Disconnect and delete the persistent watchdog SDK session."""
        if self._persistent_session is None:
            return
        self._submit(self._close_persistent_session())

    async def _close_persistent_session(self) -> None:
        session = self._persistent_session
        unsubscribe = self._persistent_session_unsubscribe
        self._persistent_session = None
        self._persistent_session_unsubscribe = None
        self._persistent_session_calls = []
        if unsubscribe is not None:
            unsubscribe()
        if session is None:
            return
        try:
            await asyncio.wait_for(session.disconnect(), timeout=5)
        except (RuntimeError, TimeoutError):
            logging.getLogger(__name__).exception("Could not disconnect the Copilot session")
        try:
            await asyncio.wait_for(self._client.delete_session(session.session_id), timeout=5)
        except (RuntimeError, TimeoutError):
            logging.getLogger(__name__).exception("Could not delete the Copilot session")

    async def _create(self, model: str, messages: list[dict], tools: list[dict],
                      parallel_tool_calls: bool, timeout_seconds: float = 120.0,
                      response_format: dict | None = None):
        system, prompt = _copilot_messages(messages)
        calls: list[Call] = []
        sdk_tools = _copilot_tools(tools, calls, self._tool_type, self._tool_result_type)
        session_options = {
            "model": model,
            "system_message": {"mode": "append", "content": system},
            "inference": {"allow_multiple_tool_calls": parallel_tool_calls},
            "tools": {
                "available_tools": self._tool_set_type().add_custom("*"),
                "definitions": sdk_tools,
            },
        }
        if model.casefold() == "fusion":
            session_options["github"] = {"capi": {"fusion_tier": "standard"}}
        session = await self._client.create_session(**session_options)
        with self._usage_lock:
            self._requested_model = model
        unsubscribe = session.on(lambda event: self._record_usage(event, model))
        cancelled = False
        try:
            send_kwargs = {"timeout": timeout_seconds}
            response = await session.send_and_wait(prompt, **send_kwargs)
            content = getattr(getattr(response, "data", None), "content", None) or ""
        except asyncio.CancelledError:
            cancelled = True
            await asyncio.wait_for(session.abort(), timeout=5)
            raise
        finally:
            unsubscribe()
            try:
                if cancelled:
                    await asyncio.wait_for(session.disconnect(), timeout=5)
                else:
                    await session.disconnect()
            except (RuntimeError, TimeoutError):
                logging.getLogger(__name__).exception("Could not disconnect the Copilot session")
            try:
                if cancelled:
                    await asyncio.wait_for(self._client.delete_session(session.session_id), timeout=5)
                else:
                    await self._client.delete_session(session.session_id)
            except (RuntimeError, TimeoutError):
                logging.getLogger(__name__).exception("Could not delete the Copilot session")
        tool_calls = [
            SimpleNamespace(
                id=call.id,
                type="function",
                function=SimpleNamespace(
                    name=call.name,
                    arguments=call.raw_args if isinstance(call.raw_args, str) else json.dumps(call.raw_args),
                ),
            )
            for call in calls
        ]
        message = SimpleNamespace(content=content, tool_calls=tool_calls or None)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=message, finish_reason="tool_calls" if tool_calls else "stop")],
            usage=None,
        )

    def create(self, model: str, messages: list[dict], tools: list[dict] = (),
               tool_choice: str = "auto", **extra):
        if self._closed:
            raise RuntimeError("Copilot client is closed")
        if tool_choice != "auto":
            raise ValueError("Copilot provider supports only tool_choice='auto'")
        if extra.get("reasoning_effort"):
            raise ValueError("Copilot provider does not support --reasoning-effort in this bot")
        extra.pop("max_tokens", None)
        unsupported = set(extra) - {"parallel_tool_calls", "reasoning_effort", "response_format",
                                    "timeout_seconds"}
        if unsupported:
            raise TypeError(f"unsupported Copilot request options: {sorted(unsupported)}")
        timeout_seconds = extra.get("timeout_seconds", 120)
        if not isinstance(timeout_seconds, (int, float)) or timeout_seconds < 1:
            raise ValueError("timeout_seconds must be a positive number")
        response_format = extra.get("response_format")
        if response_format is not None:
            if not isinstance(response_format, dict) or response_format.get("type") != "json_object":
                raise ValueError("Copilot response_format must be {'type': 'json_object'}")
        return self._submit(self._tracked_create(
            model, messages, list(tools), bool(extra.get("parallel_tool_calls", True)),
            float(timeout_seconds), response_format))

    async def _shutdown(self) -> None:
        requests = list(self._requests)
        for task in requests:
            task.cancel()
        if requests:
            results = await asyncio.gather(*requests, return_exceptions=True)
            for result in results:
                if isinstance(result, Exception):
                    logging.getLogger(__name__).error("Copilot request cleanup failed: %s", result)
        if self._persistent_session is not None:
            await self._close_persistent_session()
        await self._client.stop()

    def close(self) -> None:
        with self._submit_lock:
            if self._closed:
                return
            self._closed = True
            future = asyncio.run_coroutine_threadsafe(self._shutdown(), self._loop)
        try:
            future.result()
        finally:
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._thread.join()


@dataclass
class Stats:
    memory: str = ""
    turns: int = 0
    tool_calls: int = 0
    bad_calls: int = 0
    skipped_calls: int = 0
    text_calls: int = 0
    nudges: int = 0
    prompt_tokens: int | None = 0
    cached_tokens: int | None = 0
    completion_tokens: int | None = 0
    largest_prompt: int | None = 0
    cost_usd: float | None = 0.0
    stop: str = ""
    errors: list[str] = field(default_factory=list)


def calls_from_text(content: str, allowed: set[str]) -> list[Call]:
    """Recover tool calls a model wrote as JSON text, e.g. {"name": "observe", "arguments": {"radius": 20}}."""
    text = THINK.sub("", content or "")
    dec, out, i = json.JSONDecoder(), [], 0
    while (i := text.find("{", i)) != -1:
        try:
            obj, end = dec.raw_decode(text, i)
        except ValueError:
            i += 1
            continue
        i = end
        if isinstance(obj, dict) and obj.get("name") in allowed:
            args = obj.get("arguments", obj.get("parameters", {}))
            out.append(Call(None, obj["name"], args))
    return out


def parse_args(raw: Any) -> dict:
    if isinstance(raw, dict):
        return dict(raw)
    if raw in (None, ""):
        return {}
    args = json.loads(raw)
    if not isinstance(args, dict):
        raise ValueError("arguments must be a JSON object")
    return args


def trim_history(messages: list[dict], keep_full: int, limit: int = 240) -> None:
    """Full mode: shorten all but the last `keep_full` tool results (every message is kept, so pairing holds)."""
    results = [m for m in messages if m["role"] == "tool" or m.get("_result")]
    for m in results[:-keep_full] if keep_full else results:
        if len(m["content"]) > limit and not m.get("_trimmed"):
            m["content"] = m["content"][:limit] + "...(trimmed; observe again if you need it)"
            m["_trimmed"] = True


def wire(messages: list[dict]) -> list[dict]:
    return [{k: v for k, v in m.items() if not k.startswith("_")} for m in messages]


def _for_window(name: str, out: dict) -> dict:
    """Compact mode: an observe's payload lives in MAP/STATE, so the turn log keeps only the outcome."""
    if name == "observe" and out.get("ok"):
        return {"ok": True, "data": "shown in MAP and STATE", "budgets": out.get("budgets")}
    return out


def play(run: Run, task: dict, constants: dict, client, model: str, strict: bool = False,
         memory: str = "compact", window: int = 3, parallel: bool = True,
         max_turns: int = 300, max_nudges: int = 3, keep_full: int = 6, reasoning_effort: str | None = None,
         max_cost_usd: float | None = None, log: Callable[..., None] = print,
         transcript: Callable[[dict], None] | None = None, confirm_early_end: float | None = None,
         provider: str | None = None) -> dict:
    """max_cost_usd: stop before a turn that could push the model bill past this (needs the model in PRICES).
    transcript: called once per turn with what the model wrote and called, for later analysis.
    confirm_early_end: an end_run while more than this share of the ticks is left is answered with a
    reminder; the model has to call end_run again to really end."""
    end_warned = False
    if max_cost_usd is not None and not getattr(client, "supports_cost_estimate", True):
        raise ValueError("USD cost caps are unavailable for Copilot; configure a GitHub AI credits budget instead")
    if strict and not getattr(client, "supports_cost_estimate", True):
        raise ValueError("strict OpenAI tool mode is unavailable for Copilot")
    if max_cost_usd is not None and model not in PRICES:
        raise ValueError(f"no price known for {model}; add it to PRICES to use a cost cap")
    compact = memory == "compact"
    tools = openai_tools(task, strict, memo=compact)
    allowed = {t["function"]["name"] for t in tools}
    extra: dict[str, Any] = {}
    if provider == "nib" or getattr(client, "_factorioai_output_tokens", None) == 6000:
        extra["max_tokens"] = 6000
    if not parallel or strict:
        extra["parallel_tool_calls"] = False
    if reasoning_effort:      # reasoning models: thinking tokens are billed as output, the biggest cost left
        extra["reasoning_effort"] = reasoning_effort
    system = system_prompt(task, constants) + (MEMORY_PROMPT if compact else "") + (BATCH_PROMPT if parallel else "")

    ledger = Ledger(task, run.budgets)
    head = [{"role": "system", "content": system}, {"role": "user", "content": START}]
    history: list[dict] = list(head)            # full mode
    turns: list[list[dict]] = []                # compact mode: one list of messages per turn
    stats, idle = Stats(memory=memory), 0
    if not getattr(client, "supports_cost_estimate", True):
        stats.prompt_tokens = stats.cached_tokens = stats.completion_tokens = stats.largest_prompt = None
        stats.cost_usd = None

    def request() -> list[dict]:
        if not compact:
            return wire(history)
        msgs = list(head)
        if ledger.map:
            msgs.append({"role": "user", "content": ledger.map})
        for t in turns[-window:] if window else []:
            msgs += t
        msgs.append({"role": "user", "content": ledger.render()})
        return wire(msgs)

    last_turn_cost = 0.0
    try:
        while stats.turns < max_turns:
            if max_cost_usd is not None and stats.cost_usd + 2 * last_turn_cost >= max_cost_usd:
                stats.stop = "cost_cap"
                break
            stats.turns += 1
            try:
                resp = serial_nib_call(
                    client,
                    lambda: client.chat.completions.create(
                        model=model,
                        messages=request(),
                        tools=tools,
                        tool_choice="auto",
                        **extra,
                    ),
                )
            except Exception as e:  # noqa: BLE001
                # e.g. gpt-6.1-terra: "Function tools with reasoning_effort are not supported ... set
                # reasoning_effort to 'none'". Nothing is billed for the refused call; retry once that way.
                if "reasoning_effort" not in str(e) or extra.get("reasoning_effort") == "none":
                    raise
                log("model refuses tools with reasoning on; retrying with reasoning_effort='none'")
                extra["reasoning_effort"] = "none"
                stats.errors.append("reasoning_effort set to 'none' (the model refused tools with reasoning)")
                resp = serial_nib_call(
                    client,
                    lambda: client.chat.completions.create(
                        model=model,
                        messages=request(),
                        tools=tools,
                        tool_choice="auto",
                        **extra,
                    ),
                )
            usage = getattr(resp, "usage", None)
            if usage:
                stats.prompt_tokens = (stats.prompt_tokens or 0) + (usage.prompt_tokens or 0)
                stats.completion_tokens = (stats.completion_tokens or 0) + (usage.completion_tokens or 0)
                stats.largest_prompt = max(stats.largest_prompt or 0, usage.prompt_tokens or 0)
                details = getattr(usage, "prompt_tokens_details", None)
                stats.cached_tokens = (stats.cached_tokens or 0) + (
                    (getattr(details, "cached_tokens", 0) or 0) if details else 0)
                total = cost_usd(model, stats.prompt_tokens, stats.cached_tokens, stats.completion_tokens)
                if total is not None and stats.cost_usd is not None:
                    last_turn_cost, stats.cost_usd = total - stats.cost_usd, total
            msg = resp.choices[0].message
            content = msg.content or ""
            calls = [Call(tc.id, tc.function.name, tc.function.arguments) for tc in (msg.tool_calls or [])]
            if not parallel:
                calls = calls[:1]

            turn: list[dict] = []
            if calls:
                turn.append({"role": "assistant", "content": content, "tool_calls": [
                    {"id": c.id, "type": "function", "function": {
                        "name": c.name,
                        "arguments": c.raw_args if isinstance(c.raw_args, str) else json.dumps(c.raw_args)}}
                    for c in calls]})
            else:
                calls = calls_from_text(content, allowed)[: None if parallel else 1]
                turn.append({"role": "assistant", "content": content})
                stats.text_calls += len(calls)

            if not calls:
                if resp.choices[0].finish_reason == "content_filter" or idle >= max_nudges:
                    stats.stop = "content_filter" if resp.choices[0].finish_reason == "content_filter" else "no_tool_calls"
                    break
                idle += 1
                stats.nudges += 1
                turn.append({"role": "user", "content": NUDGE})
                (history.extend if not compact else lambda t: turns.append(list(t)))(turn)
                continue
            idle = 0

            ended = failed = False
            for c in calls:
                stats.tool_calls += 1
                args: dict = {}
                if failed or ended:
                    out = SKIPPED
                    stats.skipped_calls += 1
                elif c.name not in allowed:
                    out = {"error": "unknown_tool", "message": f"no tool named {c.name!r}; use one of {sorted(allowed)}"}
                    ledger.record(c.name, args, out)
                else:
                    try:
                        args = parse_args(c.raw_args)
                    except ValueError as e:
                        out = {"error": "bad_arguments", "message": f"arguments are not a JSON object: {e}"}
                        ledger.record(c.name, args, out)
                    else:
                        memo = args.pop("memo", None)
                        if isinstance(memo, str) and memo.strip():
                            ledger.notes = memo.strip()[:600]
                        b = run.budgets
                        total = (task.get("budgets") or {}).get("ticks") or 0
                        early = (c.name == "end_run" and not end_warned and total and confirm_early_end is not None
                                 and (b.get("ticks_left") or 0) > confirm_early_end * total)
                        if early:
                            end_warned = True
                            left = b.get("ticks_left") or 0
                            out = {"ended": False, "message": (
                                f"Not ended yet: you still have {left} of {total} ticks ({left / 3600:.1f} game minutes) "
                                f"and {b.get('actions_left')} actions. Only the window after the build time is scored, so "
                                "ending early gains nothing. Use the time to reach the next tier, or call end_run "
                                "again to really end.")}
                        else:
                            out = run_tool(run, c.name, args)
                        if c.name == "end_run" and not early:
                            ended = True
                        elif c.name != "end_run":
                            ledger.record(c.name, args, out)
                if out is not SKIPPED and ("error" in out or out.get("ok") is False):
                    failed = True
                    stats.bad_calls += "error" in out   # never reached the game: unknown, malformed or refused
                shown = _for_window(c.name, out) if compact else out
                if c.id is not None:
                    turn.append({"role": "tool", "tool_call_id": c.id, "content": dumps(shown)})
                else:
                    turn.append({"role": "user", "_result": True, "content": f"Result of {c.name}: {dumps(shown)}"})

            if compact:
                turns.append(turn)
            else:
                history.extend(turn)
                trim_history(history, keep_full)
            if transcript:
                transcript({"turn": stats.turns, "text": content[:2000],
                            "cost_usd": round(stats.cost_usd, 4) if stats.cost_usd is not None else None,
                            "calls": [{"name": c.name, "args": c.raw_args if isinstance(c.raw_args, str)
                                       else json.dumps(c.raw_args)} for c in calls],
                            "results": [m["content"][:300] for m in turn if m.get("role") == "tool" or m.get("_result")]})
            b = run.budgets
            spend = f"${stats.cost_usd:.2f}" if stats.cost_usd is not None else "Copilot credits via GitHub"
            log(f"turn {stats.turns}: {', '.join(c.name for c in calls)} | actions left {b.get('actions_left')}, "
                f"ticks left {b.get('ticks_left')}, points {ledger.score} | {spend}")
            if ended:
                stats.stop = "end_run"
                break
            if budgets_spent(run):
                stats.stop = "budgets_spent"
                break
        else:
            stats.stop = "max_turns"
    except Exception as e:  # model API down, auth error, etc.: still end the run so the slot frees up
        stats.stop = "model_error"
        stats.errors.append(repr(e)[:300])
        log("model call failed:", repr(e)[:300])

    result = finish(run, task)
    if stats.cost_usd is not None:
        stats.cost_usd = round(stats.cost_usd, 4)
    result["bot"] = {"model": model, **vars(stats)}
    usage_summary = getattr(client, "usage_summary", None)
    if callable(usage_summary):
        result["bot"]["copilot_usage"] = usage_summary()
    return result


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--url", default=os.environ.get("ARENA_URL", "http://127.0.0.1:8710"))
    ap.add_argument("--token", default=os.environ.get("ARENA_TOKEN", ""))
    ap.add_argument("--task", default="level1-iron")
    ap.add_argument("--mode", default="practice")
    ap.add_argument("--provider", choices=sorted(PROVIDERS), default="ollama")
    ap.add_argument("--model", help="model name; defaults depend on --provider")
    ap.add_argument("--base-url", help="override the provider's API base URL")
    ap.add_argument("--api-key-env", help="name of the env var that holds the API key")
    ap.add_argument("--memory", choices=["compact", "full"], default="compact")
    ap.add_argument("--window", type=int, default=3, help="compact mode: recent turns shown verbatim")
    ap.add_argument("--parallel", action=argparse.BooleanOptionalAction, default=True,
                    help="allow several tool calls per turn (default on)")
    ap.add_argument("--strict", action=argparse.BooleanOptionalAction, default=False,
                    help="OpenAI strict tool schemas (turns batching off)")
    ap.add_argument("--reasoning-effort", choices=["none", "minimal", "low", "medium", "high", "xhigh"],
                    help="for reasoning models; lower means fewer billed thinking tokens")
    ap.add_argument("--max-turns", type=int, default=300)
    ap.add_argument("--max-cost", type=float, help="stop before the model bill for this run passes this many USD")
    ap.add_argument("--api", choices=["chat", "responses"],
                    help="OpenAI API to call (default: responses for --provider openai, chat otherwise)")
    args = ap.parse_args()

    if args.provider == "copilot":
        if args.base_url or args.api_key_env:
            ap.error("--base-url and --api-key-env do not apply to Copilot")
        if args.api is not None:
            ap.error("--api selects an OpenAI API and does not apply to Copilot")
        if args.reasoning_effort is not None:
            ap.error("--reasoning-effort is not supported by the Copilot provider")
        if args.strict:
            ap.error("--strict is an OpenAI tool option and does not apply to Copilot")
        if args.max_cost is not None:
            ap.error("--max-cost cannot cap Copilot usage; configure a GitHub AI credits budget")

    from dotenv_lite import load_env
    load_env()                                   # OPENAI_API_KEY etc. from the project's .env
    api_key = None
    if args.api_key_env:
        api_key = os.environ.get(args.api_key_env) or sys.exit(f"{args.api_key_env} is not set")
    client = make_client(args.provider, args.base_url, api_key)
    model = args.model or (
        os.environ.get("NIB_MODEL") or PROVIDERS["nib"]["model"]
        if args.provider == "nib"
        else PROVIDERS[args.provider]["model"]
    )
    effort = args.reasoning_effort
    if (args.api or ("responses" if args.provider == "openai" else "chat")) == "responses":
        client, effort = ResponsesAdapter(client, args.reasoning_effort or "low"), None

    arena = ArenaClient(args.url, args.token)
    rules = arena.rules()
    task = next(t for t in rules["tasks"] if t["id"] == args.task)
    run = arena.start_run(args.task, args.mode)
    print("run", run.id, run.state.get("map"), "model", model, "memory", args.memory)
    try:
        result = play(run, task, rules["constants"], client, model, strict=args.strict, memory=args.memory,
                      window=args.window, parallel=args.parallel and not args.strict, max_turns=args.max_turns,
                      reasoning_effort=effort, max_cost_usd=args.max_cost, confirm_early_end=0.25,
                      provider=args.provider)
    finally:
        close = getattr(client, "close", None)
        if close:
            close()
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
