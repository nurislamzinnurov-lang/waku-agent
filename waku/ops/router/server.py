"""Aggregator server: one OpenAI-compatible endpoint, many providers, pooled
keys, streaming, per-provider fallback. Run with `waku router` (port 8787)."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

import httpx
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

from waku.ops.router.defaults import DEFAULT_CHAIN, DEFAULT_PORT, DEFAULT_PROVIDERS

# Errors that mean "this key/endpoint is temporarily unusable — try the next":
_RETRY_HINTS = ("429", "401", "403", "500", "502", "503", "504",
                "rate limit", "quota", "insufficient", "busy", "overload",
                "timed out", "timeout", "connection", "eof", "closed")
# Optional request params we forward to upstream providers:
_FORWARD = ("messages", "temperature", "top_p", "max_tokens", "max_completion_tokens",
            "stop", "n", "presence_penalty", "frequency_penalty", "seed",
            "tools", "tool_choice", "response_format", "user")


def _load_config(home: Path) -> dict:
    cfg_path = home / "router.json"
    if not cfg_path.exists():
        providers = {}
        for name, prov in DEFAULT_PROVIDERS.items():
            prov = dict(prov)
            if not prov["keys"]:
                env_keys = (os.environ.get("DASHSCOPE_API_KEYS")
                            if name == "dashscope" else
                            os.environ.get("NVIDIA_API_KEY"))
                prov["keys"] = [k.strip() for k in (env_keys or "").split(",")
                                if k.strip()]
            providers[name] = prov
        cfg_path.write_text(json.dumps(
            {"port": DEFAULT_PORT, "chain": DEFAULT_CHAIN,
             "providers": providers}, indent=2, ensure_ascii=False),
            encoding="utf-8")
    return json.loads(cfg_path.read_text(encoding="utf-8"))


def _catalog() -> dict[str, list[str]]:
    here = Path(__file__).parent
    return json.loads((here / "models.json").read_text(encoding="utf-8"))


def _trim(kwargs: dict, drop: set) -> dict:
    return {k: v for k, v in kwargs.items() if k not in drop}


class _Upstream:
    """One provider: a pool of openai clients (one per key), round-robin."""

    def __init__(self, name: str, spec: dict):
        import openai

        self.name = name
        self.base_url = spec["base_url"]
        keys = [k.strip() for k in spec.get("keys", []) if k.strip()]
        self.keys = keys
        self.default_model = spec.get("default_model", "")
        self.timeout = float(os.getenv("WAKU_LLM_TIMEOUT", "120"))
        self._clients: list[Any] = []
        if keys:
            for key in keys:
                self._clients.append(openai.OpenAI(
                    api_key=key, base_url=self.base_url, timeout=self.timeout))
        self._idx = 0
        self.last_error = ""
        self.calls = 0

    @property
    def enabled(self) -> bool:
        return bool(self._clients)

    def _next(self) -> Any:
        client = self._clients[self._idx % len(self._clients)]
        self._idx += 1
        return client

    def _try_call(self, **kwargs) -> Any:
        last: Exception | None = None
        for _ in range(len(self._clients)):
            try:
                self.calls += 1
                return self._next().chat.completions.create(**kwargs)
            except Exception as exc:  # surface — the router decides the fallback
                last = exc
                msg = str(exc).lower()
                self.last_error = str(exc)[:300]
                if not any(h in msg for h in _RETRY_HINTS):
                    raise
        raise last or RuntimeError("provider pool exhausted")


def _model_provider_index(catalog: dict) -> dict[str, str]:
    idx: dict[str, str] = {}
    for provider, models in catalog.items():
        for m in models:
            idx.setdefault(m, provider)
    return idx


class Router:
    def __init__(self, home: Path):
        self.home = home
        self.cfg = _load_config(home)
        self.catalog = _catalog()
        self.providers = {
            name: _Upstream(name, spec)
            for name, spec in self.cfg["providers"].items()
        }
        self.chain = [p for p in self.cfg.get("chain", DEFAULT_CHAIN)
                      if p in self.providers and self.providers[p].enabled]
        if not self.chain:
            raise RuntimeError("router: no enabled providers — add keys to .waku/router.json")
        self.index = _model_provider_index(self.catalog)

    def _build_model_ids(self) -> list[dict]:
        ids: list[dict] = []
        for provider, models in self.catalog.items():
            for m in models:
                ids.append({"id": f"{provider}/{m}", "object": "model", "owned_by": provider})
                ids.append({"id": m, "object": "model", "owned_by": provider})
        return ids

    def resolve(self, requested: str) -> list[tuple[_Upstream, str]]:
        """Ordered candidates for a requested model id."""
        if "/" in requested:
            provider, model = requested.split("/", 1)
            if provider in self.providers and self.providers[provider].enabled:
                return [(self.providers[provider], model)]
            return []
        owner = self.index.get(requested)
        if owner and owner in self.providers and self.providers[owner].enabled:
            return [(self.providers[owner], requested)]
        return [(self.providers[p], self.providers[p].default_model) for p in self.chain]

    def models_list(self) -> list[dict]:
        return self._build_model_ids()

    def chat(self, requested: str, kwargs: dict, stream: bool) -> Any:
        """Try candidates in order; on a retryable failure move down the line."""
        candidates = self.resolve(requested)
        last_error = "no candidates"
        for provider, model in candidates:
            call_kwargs = dict(kwargs, model=model)
            if stream:
                call_kwargs["stream"] = True
            try:
                return provider._try_call(**call_kwargs), provider, model
            except Exception as exc:  # surface, don't crash — try the next
                last_error = f"{provider.name}: {exc}"
        raise RuntimeError(last_error)


def create_app(home: Path | None = None) -> FastAPI:
    home = home or Path(os.getenv("WAKU_HOME", ".waku"))
    router = Router(home)
    app = FastAPI(title="waku-router", version="1.0.0")

    @app.get("/health")
    def health() -> dict:
        return {
            "status": "ok",
            # per-provider diagnostics for `waku aggregator test router` and
            # the dashboard: enabled flag + call counter + last upstream error
            "providers": {name: {"enabled": p.enabled, "calls": p.calls,
                                 "last_error": p.last_error}
                          for name, p in router.providers.items()},
            "chain": router.chain,
            "models": len(router.models_list()),
        }

    @app.get("/v1/models")
    def models() -> dict:
        return {"object": "list", "data": router.models_list()}

    def _cleanup(kwargs: dict) -> dict:
        kw = {k: v for k, v in kwargs.items() if k in _FORWARD and v is not None}
        # Normalize token limits here so the client's cap actually reaches the
        # upstream: OpenAI-style max_completion_tokens becomes max_tokens
        # (not every provider accepts the former); an explicit max_tokens wins.
        if "max_completion_tokens" in kw:
            if "max_tokens" not in kw:
                kw["max_tokens"] = kw.pop("max_completion_tokens")
            else:
                kw.pop("max_completion_tokens", None)
        return kw

    @app.post("/v1/chat/completions")
    async def chat(request: Request) -> Any:
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"error": {"message": "invalid JSON body",
                                           "type": "invalid_request_error"}}, status_code=400)
        model = body.get("model", "")
        stream = bool(body.get("stream", False))
        messages = body.get("messages")
        if not isinstance(messages, list) or not messages:
            return JSONResponse({"error": {"message": "messages is required",
                                           "type": "invalid_request_error"}}, status_code=400)
        kwargs = _cleanup(body)
        created = int(time.time())

        def _id() -> str:
            return f"chatcmpl-{created}-{abs(hash(model + str(created))) & 0xFFFFFF:06x}"

        if not stream:
            try:
                response, provider, used_model = router.chat(model, kwargs, stream=False)
            except Exception as exc:  # noqa: BLE001
                return JSONResponse({"error": {"message": str(exc),
                                               "type": "upstream_error"}}, status_code=502)
            choice = response.choices[0]
            return {
                "id": _id(), "object": "chat.completion", "created": created,
                "model": used_model,
                "choices": [{
                    "index": 0,
                    "message": choice.message.model_dump(exclude_none=True),
                    "finish_reason": choice.finish_reason,
                }],
                "usage": (response.usage.model_dump() if response.usage else None),
            }

        def _gen():
            try:
                response, provider, used_model = router.chat(model, kwargs, stream=True)
            except Exception as exc:  # noqa: BLE001
                yield f"data: {json.dumps({'error': {'message': str(exc), 'type': 'upstream_error'}})}\n\n"
                yield "data: [DONE]\n\n"
                return
            try:
                for chunk in response:
                    if not getattr(chunk, "choices", None):
                        continue
                    ch = chunk.choices[0]
                    delta = ch.delta
                    piece = {
                        "id": _id(), "object": "chat.completion.chunk",
                        "created": created, "model": used_model,
                        "choices": [{
                            "index": ch.index,
                            "delta": delta.model_dump(exclude_none=True),
                            "finish_reason": ch.finish_reason,
                        }],
                    }
                    if getattr(chunk, "usage", None):
                        piece["usage"] = chunk.usage.model_dump()
                    yield f"data: {json.dumps(piece, ensure_ascii=False)}\n\n"
                yield "data: [DONE]\n\n"
            except Exception as exc:  # stream died mid-flight — surface it
                yield f"data: {json.dumps({'error': {'message': str(exc), 'type': 'upstream_error'}})}\n\n"
                yield "data: [DONE]\n\n"

        return StreamingResponse(_gen(), media_type="text/event-stream")

    return app


def main() -> None:
    home = Path(os.getenv("WAKU_HOME", ".waku"))
    port = int(os.getenv("WAKU_ROUTER_PORT", "8787"))
    router = Router(home)
    print(f"router: http://127.0.0.1:{port}/v1  (models: {len(router.models_list())}, "
          f"chain: {router.chain})")
    uvicorn.run(create_app(home), host="0.0.0.0", port=port, log_level="warning")
