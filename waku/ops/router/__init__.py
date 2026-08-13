"""Router — your own AI aggregator. One OpenAI-compatible endpoint in front of
every free/cheap key you have. Any tool or app (opencode, Cursor, custom code)
talks to it as if it were OpenAI:

    base_url = http://127.0.0.1:8787/v1   api_key = anything

Model routing: a model id with a provider prefix goes to that provider only
("dashscope/qwen3.8-max"); a bare id runs the default provider chain and falls
back down the line when one endpoint is rate-limited or down. Keys are pooled
round-robin within each provider, so five small DashScope keys behave like one
reliable one.

Config lives in .waku/router.json (auto-created from the packaged defaults on
first launch; gitignored so keys never leak). The model catalog is
router/models.json.

Endpoints:
  GET  /health                  liveness
  GET  /v1/models               every model the aggregator can serve
  POST /v1/chat/completions     OpenAI wire format, streaming and plain
"""