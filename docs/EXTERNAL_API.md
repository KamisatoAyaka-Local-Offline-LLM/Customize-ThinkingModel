# Ayaka External API — take her anywhere

The hub (`python -m ayaka hub`) exposes the whole thinking core over plain
HTTP + WebSocket. Any app — a Discord bot, a web frontend, a mobile client,
another AI agent — can talk to Ayaka, read her memory, and stream her
expressions through this one interface. The same API works with the online
(Gemini) and local (Ollama) backends; switching is a config flip on the
server, invisible to clients.

- Base URL: `http://127.0.0.1:8900` (config `hub_host`/`hub_port`)
- Interactive docs: `GET /docs` (Swagger UI, always open)
- Auth: optional. Enable with `AYAKA_HUB_API_KEYS="key1,key2"` — then every
  chat/memory endpoint requires `X-Api-Key: <key>` (WebSocket: `?api_key=`)

## Quick start

```bash
# start the hub (local, no auth)
python -m ayaka hub

# talk to her
curl -X POST http://127.0.0.1:8900/chat \
     -H "Content-Type: application/json" \
     -d '{"text": "Hello Ayaka!"}'
# -> {"reply": "...", "turn": "turn_abc123", "ts": 1798604088}
```

## Endpoints

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/` | – | service info (character, endpoints, auth mode) |
| GET | `/health` | – | provider, model, memory sizes, mood, auth mode |
| POST | `/chat` | ✓ | message in → reply out (`reply`, `turn`, `ts`) |
| WS | `/ws` | `?api_key=` | streaming: send text, receive all expression events |
| GET | `/memories?query=&kind=&top_k=` | ✓ | inspect LTM + facts |
| POST | `/remember` | ✓ | store a long-term memory (external input) |
| POST | `/set_fact` | ✓ | upsert a stable user fact |
| POST | `/consolidate` | ✓ | trigger session "sleep" (STM → LTM) |
| POST | `/reset` | ✓ | clear the short-term conversation |
| GET | `/docs`, `/openapi.json` | – | interactive docs / schema |

### Request/response shapes

`POST /chat` body: `{"text": "…", "source": "my-app"}` (text required,
1–8000 chars; `source` labels where it came from). Response includes the
`turn` id — the identity of this exchange, shared by all its events.

### WebSocket streaming contract

Connect to `ws://host:8900/ws`, send plain text messages. Every event of a
reply arrives as JSON sharing one `turn` id, terminated by `done`:

```json
{"kind": "text",       "turn": "turn_x", "content": "…reply…", ...}
{"kind": "speech",     "turn": "turn_x", "content": "…same text…", "metadata": {"lang": "en"}}
{"kind": "expression", "turn": "turn_x", "content": {"derived_from": "…", "mood": {...}}}
{"kind": "done",       "turn": "turn_x", "content": "turn_x"}
```

Clients can stop reading at `done`; a new message produces a new `turn`.
Empty/oversized messages get an `error` frame; internal failures are
isolated per message (the connection survives).

## Example client

`examples/api_client.py` in this repo — a zero-dependency client class
covering REST + WebSocket. Use it as the integration recipe:

```python
from examples.api_client import AyakaClient

client = AyakaClient("http://127.0.0.1:8900", api_key="key1")
print(client.health())
reply = client.chat("Hello Ayaka!")
asyncio.run(client.chat_stream("Tell me about Inazuma"))  # yields events until done
```

## MCP alternative

For MCP-capable hosts, the same capabilities are exposed as MCP tools
(`python -m ayaka.mcp.server`): `ayaka.chat`, `ayaka.remember`,
`ayaka.recall`, `ayaka.set_fact`, `ayaka.health`, `ayaka.consolidate`,
plus all `game.*` and `computer.*` tools. See ARCHITECTURE.md §3.5.

## Security notes

- Auth is off by default — intended for single-machine local use. Enable
  API keys before exposing the port beyond localhost.
- Keys are compared in constant time; `hub_host` defaults to `127.0.0.1`.
- The `computer.*`/`game.*` tools act as the logged-in user; keep the hub
  port private unless you deliberately want remote control.
