# ai-layer

LLM router for MDDOAI. Exposes a FastAPI service that agents (including the standalone `orchestrator` service — see `../orchestrator/README.md`) and `ui-host` call over HTTP. Free providers are tried first in priority order; commercial Claude is the last resort.

## The chain

ai-layer tries an ordered list of chain entries from top to bottom, falling back to the next one on failure. Each entry is a LiteLLM model string plus one of the stored keys, and one key can back several entries. Keys and the chain live in an encrypted SQLite store under `AI_LAYER_DATA_DIR`, not in `.env`, and the router is rebuilt whenever they change, with no restart.

On the very first start, when the store is empty, the provider keys found in the environment (see `.env.example`) are imported in the order of `MODELS` in [`router/config.py`](router/config.py). After that the store is the only source, even if every key is later deleted.

A key's model must be from the key's own provider: an entry's model string starts with the key's provider (`groq/...` for a `groq` key), and anything else is refused with a 422.

Secrets are encrypted with `MDDOAI_KEYS_ENCRYPTION_KEY`. A key saved under a different one can't be read: ai-layer still starts, leaves that key's entries out of the router, and lists the key and its entries with `readable: false` until its secret is replaced.

## Setup

```bash
pip install -r requirements.txt
cp .env.example .env
# Fill in at minimum ANTHROPIC_API_KEY, plus any free-tier keys you have
```

In Docker Compose this file is the one `MDDOAI_LLM_KEYS_FILE` names in the environment's `config.env`.
It must already exist.

## Run

```bash
uvicorn main:app --reload
```

The service starts at [http://localhost:8000](http://localhost:8000).

## API

**GET /health** — liveness check.

```bash
curl http://localhost:8000/health
# {"status":"ok"}
```

**GET /providers** — list every chain entry, top to bottom: `name` (the entry id, what `POST /chat`'s `model` names), `label` (key label and model, for people), `tier` (the LiteLLM provider, such as `groq`) and `available` (false for an entry that is switched off). Switched-off entries are listed too, so a UI can show the whole chain. `POST /chat` answers 503 while the chain is empty.

```bash
curl http://localhost:8000/providers
# [{"name": "gemini-flash", "tier": "free", "available": false}, {"name": "claude-subscription", "tier": "subscription", "available": true}, ...]
```

**Keys and the chain** — what the Settings screen calls, through the orchestrator's `/settings/...`. Every change rebuilds the router at once; no response ever carries a secret, only a `hint` of its last 4 characters.

| Endpoint | Does |
| --- | --- |
| `GET /provider-types` | every provider LiteLLM supports |
| `GET /provider-types/{provider}/models` | LiteLLM's chat models for one provider, as suggestions |
| `GET /keys`, `POST /keys` | list keys, add one (`provider`, `label`, `secret`, `added_by`) |
| `PATCH /keys/{id}`, `DELETE /keys/{id}` | rename or replace the secret; delete the key and its chain entries |
| `GET /chain`, `POST /chain` | list entries top to bottom; add one (`key_id`, `model`, optional `position`). A model from another provider than the key's is a 422. A one-token check call runs first and a failure is a 422, unless `test_first` is false |
| `PATCH /chain/{id}`, `DELETE /chain/{id}` | switch on or off (`enabled`), change `model`; remove |
| `PUT /chain/order` | the whole new order, `{"entry_ids": [...]}`, every entry exactly once |
| `POST /chain/{id}/test` | one-token check through that entry alone: `{"ok": true}` or `{"ok": false, "error": "..."}` |
| `GET /usage?hours=24` | per chain entry over the last `hours` (1 to 720): calls, successes, rate-limit / auth / other failures, tokens, average latency, the latest error. Every attempt counts, fallbacks included; rows older than 30 days are pruned on startup |

**POST /chat** — send a message and get a response. Also supports tool/function calling, so it can serve as the transport for other services (like `orchestrator`) that need an LLM to choose between tools rather than just returning text.

```bash
curl -X POST http://localhost:8000/chat \
  -H "Content-Type: application/json" \
  -d '{"messages": [{"role": "user", "content": "Which CI/CD stages are needed?"}]}'
# {"content": "...", "model": "gemini/gemini-3.5-flash-lite", "tool_calls": null}
```

Request body: `{ "messages": [...], "model": "...", "tools": [...], "tool_choice": "..." }` — `model` is optional; omit it or pass `"auto"` for the default priority order, or name one of the providers from `/providers` to start there instead (still falls back through the rest on failure). A `model` that is not in the chain now, such as an entry switched off or removed after a run picked it, runs the whole chain like `"auto"`, so a run that picked it goes on. `tools`/`tool_choice` are optional OpenAI-style tool schemas/choice strings, forwarded to `router.router.chat()` as-is only when present. See `router/router.py`'s `chat()` for the exact behavior.

Response: `{ "content": "..." | null, "model": "provider/model-name", "tool_calls": [{"function": {"name": "...", "arguments": "..."}}] | null }` — `content` is `null` when the model responded with only tool calls; `tool_calls` is `null` when it didn't call any.

Every successful call also logs a JSON line to stdout:

```json
{"timestamp": "2026-06-19T14:32:01Z", "model": "gemini/gemini-3.5-flash-lite", "provider": "gemini", "input_tokens": 120, "output_tokens": 38, "total_tokens": 158}
```

## Test

```bash
pytest
```

Run from `ai-layer/` — `pytest.ini` sets `pythonpath = .` so `from router.router import chat` resolves; running `pytest` from a different working directory will fail to import.

No real API calls are made — `litellm.completion` is mocked in tests.

## Structure

FastAPI app and routes are in `main.py`; the provider list, priority order, and LiteLLM router setup are in `router/`. See those files directly for current details.
