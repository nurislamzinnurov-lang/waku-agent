"""Default provider configuration the router is born with.

Keys are NOT packaged here — they come from the environment
(DASHSCOPE_API_KEYS, comma-separated; NVIDIA_API_KEY; GROQ_API_KEY) and are
persisted into .waku/router.json on first launch; that file is gitignored.
Empty key lists mark a provider as available-but-disabled (config-only)."""

import os


def _split_keys(raw: str | None) -> list[str]:
    return [k.strip() for k in (raw or "").split(",") if k.strip()]


DEFAULT_PROVIDERS = {
    "dashscope": {
        "type": "openai",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "keys": _split_keys(os.environ.get("DASHSCOPE_API_KEYS")),
        "default_model": "qwen3.8-max",
    },
    "groq": {
        "type": "openai",
        "base_url": "https://api.groq.com/openai/v1",
        "keys": _split_keys(os.environ.get("GROQ_API_KEY")),
        "default_model": "llama-3.3-70b-versatile",
    },
    "nvidia": {
        "type": "openai",
        "base_url": "https://integrate.api.nvidia.com/v1",
        "keys": _split_keys(os.environ.get("NVIDIA_API_KEY")),
        "default_model": "deepseek-ai/deepseek-v4-flash-0731",
    },
    "openrouter": {
        "type": "openai",
        "base_url": "https://openrouter.ai/api/v1",
        "keys": [],
        "default_model": "nvidia/nemotron-3-super-120b-a12b:free",
    },
    "zen": {
        "type": "openai",
        "base_url": "https://opencode.ai/zen/v1",
        "keys": [],
        "default_model": "deepseek-v4-flash-free",
    },
}

DEFAULT_CHAIN = ["dashscope", "groq", "nvidia", "openrouter", "zen"]

DEFAULT_PORT = 8787
