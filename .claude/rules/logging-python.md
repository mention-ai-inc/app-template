---
paths:
  - "internal/admin/**/*.py"
  - "services/**/*.py"
---

## Request-scoped logging in Python

`add_log_context(**fields)` from `control_plane.logs` is the only way a use case, service or job reports a field about a request. `flush_log_context` records every field on the request span as `context.<key>`, so the field is queryable in tracing with no second record: never call `logfire` from a service, app or job to get a field there. It merges fields with `dict.update`, which is why a key set twice keeps the last value only; never call it with `organization_id=...` or another per-item key inside a loop.

Per-item failures in batch jobs use `logger.exception(...)` instead of mutating the shared context.

Never pass `context.model_dump()` or another serialized payload to it. LLM prompts, responses, and retries go through Logfire via `llm_span` in `library/library/infrastructure/llm/telemetry.py`.

### Withheld words

- A route declares withheld words with `openapi_extra=withheld_words()` from `control_plane.presentation.withheld_words`, merged into one mapping with `tool(...)` when it is also a tool: `openapi_extra={**tool(...), **withheld_words()}`.
- An executor, listener or trigger declares them by wrapping its entrypoint: `withholding_words(executor(handler))` from `control_plane.presentation.api.app`.
- A withheld route takes its words in the request body, never in the path or query: the URL is still logged.
- Code that must not log content while words are withheld checks `words_withheld()` from `control_plane.logs` and logs `WITHHELD_WORDS` in its place, as `library/library/infrastructure/llm/run.py` does for a failed model call.
