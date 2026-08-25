"""Model access — eight providers, one loop, zero framework.

The loop speaks one dialect: Anthropic's Messages shape (system/messages/tools
in, content blocks out). Providers plug in two ways:

  anthropic wire format (native)     → Anthropic, Kimi/Moonshot, GLM/Z.ai, MiniMax
  openai wire format (thin adapter)  → OpenAI, Google Gemini, DeepSeek, OpenRouter

Pick with WAKU_PROVIDER=anthropic|openai|gemini|deepseek|minimax|kimi|glm|openrouter
and set that provider's API key in .env. Override the model ids with WAKU_MODEL /
WAKU_SMALL_MODEL if the defaults below age out — they're just strings. This
matters most for openrouter: it's a single key in front of hundreds of models,
so WAKU_MODEL=<vendor>/<model> (e.g. "google/gemini-3.5-flash") picks whichever
one you want — and its defaults below are $0 ":free" ids, so it works with no
spend at all (rate-limited). The dashboard Settings tab lists the live catalog.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from types import SimpleNamespace

from waku.config import Settings


@dataclass(frozen=True)
class Provider:
    kind: str        # 'anthropic' or 'openai' — the wire format
    key_env: str     # which env var holds the key
    base_url: str | None
    model: str       # default main model (the loop)
    small_model: str  # default cheap model (retrieval gate + consolidation)
    # Where to LIST this provider's models (the Settings picker). openai-wire
    # providers get {base_url}/models automatically; set this for providers
    # whose chat endpoint and catalog endpoint differ (e.g. kimi talks the
    # anthropic wire but lists models on its OpenAI-compatible API). The
    # defaults above are just starting points — any listed model is one click.
    catalog_url: str | None = None
    # The two models the chat switcher pins by default for this provider: a
    # flagship (top quality) and a fast one (cheap/low-latency). Distinct from
    # model/small_model — e.g. anthropic's loop default is sonnet-5, but the
    # flagship you'd showcase is opus-4.8. Blank falls back to model/small_model.
    flagship: str = ""
    fast: str = ""

    def default_pair(self) -> list[str]:
        """[flagship, fast], deduped — the switcher's default picks."""
        pair = [self.flagship or self.model, self.fast or self.small_model]
        return list(dict.fromkeys(m for m in pair if m))


PROVIDERS: dict[str, Provider] = {
    "anthropic": Provider("anthropic", "ANTHROPIC_API_KEY", None,
                          "claude-sonnet-5", "claude-haiku-4-5-20251001",
                          catalog_url="https://api.anthropic.com/v1/models",
                          flagship="claude-opus-4-8", fast="claude-sonnet-5"),
    # The gpt-5.6 REASONING models (luna/sol/terra) can't use function tools on
    # /v1/chat/completions (they need /v1/responses), so every Waku turn 400s on
    # them. The non-reasoning "chat" line DOES call tools fine; gpt-5.3-chat-latest
    # is the newest concrete one (preferred over the gpt-5-chat-latest alias so a
    # benchmark is reproducible). gpt-4.1-mini is a cheap tool-capable gate.
    # base_url is None (SDK default) so point the picker at OpenAI's catalog.
    "openai":    Provider("openai", "OPENAI_API_KEY", None,
                          "gpt-5.3-chat-latest", "gpt-4.1-mini",
                          catalog_url="https://api.openai.com/v1/models"),
    # one key, every lab's models, and a $0 tier: the default models below are
    # free ids (":free" suffix). Rate-limited (~50 req/day without credits).
    "openrouter": Provider("openai", "OPENROUTER_API_KEY", "https://openrouter.ai/api/v1",
                           "nvidia/nemotron-3-super-120b-a12b:free",
                           "google/gemma-4-26b-a4b-it:free"),
    "gemini":    Provider("openai", "GEMINI_API_KEY",
                          "https://generativelanguage.googleapis.com/v1beta/openai/",
                          "gemini-3.5-flash", "gemini-3.1-flash-lite",
                          # Google's Pro tier isn't "gemini-3.5-pro" (that id
                          # 404s); the current Pro is gemini-3.1-pro-preview.
                          flagship="gemini-3.1-pro-preview", fast="gemini-3.5-flash"),
    "deepseek":  Provider("openai", "DEEPSEEK_API_KEY", "https://api.deepseek.com",
                          "deepseek-v4-pro", "deepseek-v4-pro"),
    "minimax":   Provider("anthropic", "MINIMAX_API_KEY", "https://api.minimaxi.com/anthropic",
                          "MiniMax-M3", "MiniMax-M2"),
    # K3 is the flagship default; the gate/summarizer stays on cheap K2.6
    # (the live catalog has no plain "kimi-k2.7" — only -code variants; we
    # checked). Override with WAKU_SMALL_MODEL=kimi-k3 if your key is K3-only.
    "kimi":      Provider("anthropic", "MOONSHOT_API_KEY", "https://api.moonshot.ai/anthropic",
                          "kimi-k3", "kimi-k2.6",
                          catalog_url="https://api.moonshot.ai/v1/models",
                          flagship="kimi-k3", fast="kimi-k2.7-code-highspeed"),
    "glm":       Provider("anthropic", "ZHIPU_API_KEY", "https://api.z.ai/api/anthropic",
                          "glm-5.2", "glm-5-turbo"),
    # xAI Grok on its OpenAI-compatible endpoint. The model ids below are
    # starting points — add XAI_API_KEY and the picker lists the live catalog
    # (the authoritative source); pin whatever the current flagship/fast are.
    "xai":       Provider("openai", "XAI_API_KEY", "https://api.x.ai/v1",
                          "grok-4", "grok-4-fast",
                          catalog_url="https://api.x.ai/v1/models"),
    # OpenCode — OpenAI-compatible platform. Two endpoints: "zen" and "go"
    # share the same platform key. zen offers free models (default:
    # deepseek-v4-flash-free); go uses the standard deepseek-v4-flash.
    # The live catalog (GET /models) lists whatever the endpoint serves,
    # and the picker is the authoritative menu.
    "opencode_zen": Provider("openai", "OPENCODE_ZEN_API_KEY",
                               "https://opencode.ai/zen/v1",
                               "deepseek-v4-flash-free", "deepseek-v4-flash-free"),
    "opencode_go":  Provider("openai", "OPENCODE_GO_API_KEY",
                               "https://opencode.ai/zen/go/v1",
                               "deepseek-v4-flash", "deepseek-v4-flash"),
    # Groq — LPU inference: near-instant TTFT (the cure for dashscope's
    # 20-60s per-call latency that makes GORD feel frozen). Model ids below
    # are starting points — the picker lists the live catalog, pin the
    # current flagship there.
    "groq":      Provider("openai", "GROQ_API_KEY", "https://api.groq.com/openai/v1",
                          "groq/compound", "groq/compound-mini",
                          flagship="groq/compound", fast="groq/compound-mini"),
    # DashScope (Alibaba Cloud) — one endpoint, every lab's models: the full
    # Qwen family, DeepSeek V3/V4, GLM 5.x, Kimi K2.x, MiniMax, plus vision,
    # image-gen, TTS/ASR. DASHSCOPE_API_KEYS accepts a comma-separated POOL of
    # keys (or DASHSCOPE_API_KEY for one) — the loop round-robins across them
    # and retries the next key when one is rate-limited or down, so several
    # cheap/free keys behave like one reliable one. Override models with
    # WAKU_MODEL / WAKU_SMALL_MODEL (e.g. deepseek-v4-flash, glm-5.2, kimi-k2.7-code).
    "dashscope": Provider("openai", "DASHSCOPE_API_KEYS",
                          "https://dashscope.aliyuncs.com/compatible-mode/v1",
                          "qwen3.8-max", "deepseek-v4-flash",
                          flagship="qwen3.8-max", fast="deepseek-v4-flash"),
}


def _split_keys(value: str) -> list[str]:
    """'sk-a, sk-b, sk-c' (commas, newlines, spaces) -> ['sk-a','sk-b','sk-c']."""
    return [k.strip() for k in re.split(r"[\s,]+", value) if k.strip()]


def get_client(settings: Settings):
    """Build the client for settings.provider and fill in default model ids.
    Returns anything with .messages.create(...) in the Anthropic shape."""
    provider = PROVIDERS.get(settings.provider)
    if provider is None:
        raise SystemExit(f"Unknown WAKU_PROVIDER '{settings.provider}'. "
                         f"Pick one of: {', '.join(PROVIDERS)}")

    # .strip() so a trailing newline/space from a copy-paste doesn't corrupt the
    # auth header (headers are latin-1; a stray non-ASCII char errors cryptically).
    raw_key = (settings.api_key or os.getenv(provider.key_env, "")).strip()
    if not raw_key:
        raise SystemExit(
            f"No API key for provider '{settings.provider}'. "
            f"Set {provider.key_env} in .env (see .env.example)."
        )
    for api_key in _split_keys(raw_key):
        try:
            api_key.encode("latin-1")
        except UnicodeEncodeError:
            raise SystemExit(
                f"{provider.key_env} contains a non-ASCII character (e.g. a smart quote "
                f"or arrow from a bad paste). Re-paste the key with no spaces or line breaks."
            )

    settings.model = settings.model or provider.model
    settings.small_model = settings.small_model or provider.small_model
    base_url = settings.base_url or provider.base_url

    # a hung network call must never freeze a turn silently
    timeout = float(os.getenv("WAKU_LLM_TIMEOUT", "120"))

    def build(api_key: str):
        if provider.kind == "anthropic":
            import anthropic

            kwargs: dict = {"api_key": api_key, "timeout": timeout}
            if base_url:
                kwargs["base_url"] = base_url
            return anthropic.Anthropic(**kwargs)
        return OpenAICompatClient(api_key=api_key, base_url=base_url, timeout=timeout)

    keys = _split_keys(raw_key)
    if len(keys) > 1:
        return PooledClient([build(k) for k in keys])
    return build(keys[0])


class PooledClient:
    """One Messages-shaped interface in front of a POOL of keyed clients.

    Round-robins across the pool for every call; when a key is rate-limited,
    out of quota, or the endpoint 5xxs, it retries with the next key — so a
    handful of cheap/free keys behaves like one reliable one. Non-quota errors
    (bad model id, malformed prompt) raise immediately: they'd fail identically
    on every key, and retrying them would just mask the real bug.
    """

    _RETRY_HINTS = ("429", "401", "403", "500", "502", "503", "504",
                    "rate limit", "quota", "insufficient", "busy", "overload")

    def __init__(self, clients: list):
        if not clients:
            raise ValueError("PooledClient needs at least one client")
        self._clients = clients
        self._idx = 0
        self.messages = SimpleNamespace(create=self._create, stream=self._stream)

    def _try(self, method: str, **kwargs):
        last: Exception | None = None
        for _ in range(len(self._clients)):
            client = self._clients[self._idx % len(self._clients)]
            self._idx += 1
            try:
                return getattr(client.messages, method)(**kwargs)
            except Exception as exc:  # surface, don't crash — see note above
                last = exc
                msg = str(exc).lower()
                if not any(hint in msg for hint in self._RETRY_HINTS):
                    raise
        raise last

    def _create(self, **kwargs):
        return self._try("create", **kwargs)

    def _stream(self, **kwargs):
        return _PooledStream(self, kwargs)


class _PooledStream:
    """Stream wrapper that restarts on the next key if the first one refuses
    to serve (auth/quota) — a stream that dies mid-iteration is left alone."""

    def __init__(self, pool: PooledClient, kwargs: dict):
        self._pool = pool
        self._kwargs = kwargs
        self._inner = None

    def __enter__(self):
        last: Exception | None = None
        for _ in range(len(self._pool._clients)):
            try:
                self._inner = self._pool._try("stream", **self._kwargs)
                self._inner.__enter__()
                return self
            except Exception as exc:
                last = exc
                msg = str(exc).lower()
                if not any(hint in msg for hint in PooledClient._RETRY_HINTS):
                    raise
        raise last

    def __exit__(self, *exc):
        if self._inner is not None:
            return self._inner.__exit__(*exc)
        return False

    @property
    def text_stream(self):
        if self._inner is None:
            raise RuntimeError("enter the stream before iterating")
        return self._inner.text_stream

    def get_final_message(self):
        return self._inner.get_final_message()


class OpenAICompatClient:
    """Speaks the Anthropic Messages shape the loop expects, backed by an
    OpenAI-style chat.completions API. ~60 lines is the entire difference
    between the two wire formats — worth reading once.
    """

    def __init__(self, api_key: str, base_url: str | None = None, timeout: float = 120.0):
        import openai

        self._client = openai.OpenAI(
            api_key=api_key, base_url=base_url, timeout=timeout,
            # NO silent SDK retries: a dead connection otherwise burns
            # 3x the timeout in total silence (26.08 mute case). The loop's
            # own retry policy retries VISIBLY, with observer events.
            max_retries=int(os.getenv("WAKU_OPENAI_RETRIES", "0")))
        self.messages = SimpleNamespace(create=self._create, stream=self._stream)

    @staticmethod
    def _thinking_extra(model: str) -> dict:
        """Deep-thinking mode for reasoning models (GLM/Qwen3), env-gated:
        WAKU_THINKING=1 enables it. The extra fields ride in extra_body (raw
        JSON on the wire). If the endpoint rejects them, _call strips and
        retries once — a wrong thinking flag degrades to a normal call,
        never kills the turn."""
        if os.getenv("WAKU_THINKING", "").strip() != "1":
            return {}
        m = (model or "").lower()
        if "glm" in m:
            return {"extra_body": {"thinking": {"type": "enabled"}}}
        if "qwen3" in m or "qwq" in m:
            return {"extra_body": {"enable_thinking": True}}
        return {}

    def _to_openai(self, *, model, messages, max_tokens, system=None, tools=None) -> dict:
        oai_messages = []
        if system:
            oai_messages.append({"role": "system", "content": system})
        for message in messages:
            content = message["content"]
            if isinstance(content, str):
                oai_messages.append({"role": message["role"], "content": content})
            elif message["role"] == "assistant":
                # anthropic content blocks → assistant text + tool_calls
                text = "".join(b.text for b in content if getattr(b, "type", "") == "text")
                calls = []
                for b in content:
                    if getattr(b, "type", "") != "tool_use":
                        continue
                    call = {"id": b.id, "type": "function",
                            "function": {"name": b.name, "arguments": json.dumps(b.input)}}
                    extra = getattr(b, "extra", None)   # Gemini thought_signature
                    if extra:
                        call["extra_content"] = extra
                    calls.append(call)
                entry: dict = {"role": "assistant", "content": text}
                if calls:
                    entry["tool_calls"] = calls
                oai_messages.append(entry)
            else:
                # anthropic tool_result blocks → one 'tool' message each
                for block in content:
                    if isinstance(block, dict) and block.get("type") == "tool_result":
                        oai_messages.append({
                            "role": "tool",
                            "tool_call_id": block["tool_use_id"],
                            "content": block["content"] or "",
                        })

        kwargs: dict = {"model": model, "messages": oai_messages,
                        "max_completion_tokens": max_tokens}
        kwargs.update(self._thinking_extra(model))
        if tools:
            kwargs["tools"] = [
                {"type": "function",
                 "function": {"name": t["name"], "description": t["description"],
                              "parameters": t["input_schema"]}}
                for t in tools
            ]
        return kwargs

    def _call(self, kwargs: dict, **extra):
        """Run chat.completions.create with two fallbacks:
        (1) max_tokens key-name fallback (older OpenAI-compatible endpoints
        only know max_tokens, not max_completion_tokens) — retried only when
        the error is ABOUT that param;
        (2) thinking-extra fallback — when WAKU_THINKING=1 added extra_body
        fields and the endpoint 400s on them, retry once WITHOUT them so a
        wrong flag degrades to a normal call instead of killing the turn."""
        try:
            return self._client.chat.completions.create(**kwargs, **extra)
        except Exception as exc:
            m = str(exc).lower()
            if "extra_body" in kwargs and any(
                    h in m for h in ("thinking", "enable_thinking", "unknown parameter",
                                     "invalid parameter", "not support", "unexpected",
                                     "extra_body", "400")):
                k = dict(kwargs)
                k.pop("extra_body", None)
                try:
                    return self._client.chat.completions.create(**k, **extra)
                except Exception as exc2:
                    m2 = str(exc2).lower()
                    if "max_completion_tokens" not in m2 and "max_tokens" not in m2:
                        raise
                    k2 = dict(k)
                    k2["max_tokens"] = k2.pop("max_completion_tokens", None)
                    return self._client.chat.completions.create(**k2, **extra)
            if "max_completion_tokens" not in m and "max_tokens" not in m:
                raise
            k = dict(kwargs)
            k["max_tokens"] = k.pop("max_completion_tokens", None)
            return self._client.chat.completions.create(**k, **extra)

    def _create(self, *, model, messages, max_tokens, system=None, tools=None, timeout=None):
        response = self._call(self._to_openai(
            model=model, messages=messages, max_tokens=max_tokens, system=system, tools=tools),
            **( {"timeout": timeout} if timeout else {} ))
        if not getattr(response, "choices", None):
            # some OpenAI-compatible endpoints (e.g. OpenRouter on a rate
            # limit) return 200 with an error body and no choices: surface
            # that message instead of dying on a TypeError below
            err = getattr(response, "error", None) or "endpoint returned no choices"
            raise RuntimeError(f"{model}: {err}")
        choice = response.choices[0].message
        blocks = []
        if choice.content:
            blocks.append(SimpleNamespace(type="text", text=choice.content))
        for call in choice.tool_calls or []:
            blocks.append(SimpleNamespace(
                type="tool_use", id=call.id, name=call.function.name,
                input=json.loads(call.function.arguments or "{}"),
                # Gemini's thinking models attach a thought_signature here and
                # REQUIRE it echoed back with the tool call next turn, else the
                # follow-up 400s ("missing a thought_signature"). Carry it so
                # _to_openai can put it back. None for every other provider.
                extra=getattr(call, "extra_content", None),
            ))
        usage = getattr(response, "usage", None)
        return SimpleNamespace(
            stop_reason="tool_use" if choice.tool_calls else "end_turn",
            usage=SimpleNamespace(
                input_tokens=getattr(usage, "prompt_tokens", 0),
                output_tokens=getattr(usage, "completion_tokens", 0),
            ),
            content=blocks,
        )

    def _stream(self, *, model, messages, max_tokens, system=None, tools=None, on_open=None):
        """Anthropic-shaped streaming over an OpenAI chat.completions stream —
        same two-format bridge as _create, but yielding text as it arrives.
        Used by the loop when stream=True (e.g. the dashboard's live chat)."""
        kwargs = self._to_openai(
            model=model, messages=messages, max_tokens=max_tokens, system=system, tools=tools)
        return _OpenAIStream(self, kwargs, on_open=on_open)


class _OpenAIStream:
    """A context manager mirroring anthropic's messages.stream(): iterate
    .text_stream for text deltas, then .get_final_message() for the assembled
    Anthropic-shaped response (text + reassembled tool calls + usage)."""

    def __init__(self, client: OpenAICompatClient, kwargs: dict, on_open=None):
        self._client = client
        self._kwargs = kwargs
        self._on_open = on_open   # called with the live SDK stream object,
        #                          # so a Stop can close() it from another
        #                          # thread and break the network wait NOW
        self._text: list[str] = []
        self._tools: dict[int, dict] = {}   # index → {id, name, args}
        self._usage = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    @property
    def text_stream(self):
        stream = self._client._call(
            self._kwargs, stream=True, stream_options={"include_usage": True})
        if self._on_open:
            self._on_open(stream)
        for chunk in stream:
            if getattr(chunk, "usage", None):
                self._usage = chunk.usage
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta
            if getattr(delta, "content", None):
                self._text.append(delta.content)
                yield delta.content
            for tc in (getattr(delta, "tool_calls", None) or []):
                slot = self._tools.setdefault(tc.index, {"id": None, "name": "", "args": ""})
                if tc.id:
                    slot["id"] = tc.id
                if tc.function and tc.function.name:
                    slot["name"] = tc.function.name
                if tc.function and tc.function.arguments:
                    slot["args"] += tc.function.arguments

    def get_final_message(self):
        blocks = []
        text = "".join(self._text)
        if text:
            blocks.append(SimpleNamespace(type="text", text=text))
        for slot in self._tools.values():
            blocks.append(SimpleNamespace(
                type="tool_use", id=slot["id"], name=slot["name"],
                input=json.loads(slot["args"] or "{}")))
        usage = self._usage
        return SimpleNamespace(
            stop_reason="tool_use" if self._tools else "end_turn",
            usage=SimpleNamespace(
                input_tokens=getattr(usage, "prompt_tokens", 0),
                output_tokens=getattr(usage, "completion_tokens", 0)),
            content=blocks,
        )
