# bonzai-agentic-browser-tool

Backend microservice for the iO Bonzai `browser_use` agent tool. Drives a real
web browser hosted on **Azure Playwright Workspaces** to complete interactive
tasks (login, multi-step flows, form fills, data extraction from rendered or
authenticated pages) on behalf of a LibreChat agent.

```
LibreChat API (Node)            ──HTTP/SSE─►  this service  ──wss──►  Azure Playwright Workspace
   ▲                                              │                       (managed Chromium pool)
   │ tool: browser_use(task, ...)                 │
   │                                              ▼
   └─ streams steps + final answer       Custom agent loop using LiteLLM
                                         (model = whichever model the
                                          calling LibreChat agent uses)
```

The only client is the iO Bonzai (LibreChat fork) API server. The Node side
lives in the iO Bonzai repo at `api/app/clients/tools/bonzai/BrowserUse.js`,
and the full contract is documented there in `docs/bonzai/BROWSER_TOOL.md`.

## Why a separate service?

- Browser sessions are stateful and long-lived; bad fit inside the LibreChat
  Node process.
- Python + Playwright + an agent loop has a natural home here.
- One env per workspace (`staging`, `prod`) — clean blast-radius isolation.

## API

### `GET /healthz`

Returns `{"ok": true}` plus the configured Azure Playwright endpoint (no token).

### `POST /run`  → `text/event-stream`

Request body (JSON):

```jsonc
{
  "task": "Search 'browser-use' on Google and return the first 3 results",
  "start_url": "https://www.google.com",   // optional
  "allowed_domains": ["google.com", "*.google.com"],  // optional
  "max_steps": 15,                          // optional, default 15, max 40
  "sensitive_data": { "USERNAME": "..." }, // optional, never sent to LLM
  "use_vision": true,                       // optional, default true

  "model": "gpt-4o",                        // required - LiteLLM model name
  "litellm_base_url": "https://litellm.bonzai.internal",
  "litellm_api_key": "...",                // forwarded by LibreChat

  "run_id": "userId:convId:t0:1700000000",
  "user_id": "...",
  "conversation_id": "..."
}
```

SSE events streamed back (one JSON object per `data:` line):

```
data: {"event":"step",     "step":1, "action":"navigate", "url":"...", "pageTitle":"...", "screenshotUrl":"data:image/jpeg;base64,...", "reasoning":"..."}
data: {"event":"step",     "step":2, ...}
data: {"event":"result",   "url":"...", "pageTitle":"...", "snippet":"...", "content":"...", "highlights":[], "screenshotUrl":"..."}
data: {"event":"complete", "output":"final answer for the LLM", "totalSteps":7, "durationMs":18234}
data: {"event":"error",    "message":"..."}     # logged but doesn't abort
```

The Node side parses these in `api/app/clients/tools/bonzai/util/processBrowserSteps.js`.

## Local dev

```bash
cd bonzai-agentic-browser-tool
cp .env.example .env       # fill in Azure Playwright + LiteLLM + service key
docker compose up --build
# Service listens on http://localhost:8088
```

Then in your iO Bonzai `.env` set:

```
BONZAI_AGENTIC_BROWSER_TOOL_URL=http://localhost:8088
BONZAI_AGENTIC_BROWSER_TOOL_KEY=<same value as in this service's .env>
```

If you run the LibreChat API in Docker too, use `host.docker.internal:8088`
(Windows / macOS) or the appropriate compose-network hostname.

Smoke-test the endpoint:

```bash
curl -N -X POST http://localhost:8088/run \
  -H "Content-Type: application/json" \
  -H "X-IO-Service-Key: $BONZAI_AGENTIC_BROWSER_TOOL_KEY" \
  -d '{
    "task": "Open example.com and return the page title.",
    "start_url": "https://example.com",
    "max_steps": 3,
    "model": "gpt-4o-mini",
    "litellm_base_url": "https://litellm.bonzai.internal",
    "litellm_api_key": "sk-...",
    "run_id": "local-smoke",
    "user_id": "dev",
    "conversation_id": "dev"
  }'
```

## Deploy

Two environments, mirroring the Azure Playwright workspaces:

| Env | URL the LibreChat API points at | Azure Playwright workspace |
|---|---|---|
| dev / staging | `https://browser-staging.bonzai.internal` | `pw-bonzai-staging` |
| prod          | `https://browser-prod.bonzai.internal`    | `pw-bonzai-prod` |

Recommended target: **Azure Container Apps** (same tenant as the workspace,
managed identity friendly). The Dockerfile is portable to AKS or any container
runtime; only `PLAYWRIGHT_SERVICE_*` env vars need to differ between envs.

## Configuration (env vars)

See `.env.example` for the full list. The mandatory ones:

| Var | Purpose |
|---|---|
| `PLAYWRIGHT_SERVICE_URL` | wss URL of the Azure Playwright workspace, ending in `/browsers` |
| `PLAYWRIGHT_SERVICE_ACCESS_TOKEN` | Workspace access token (token auth must be enabled in portal) |
| `BONZAI_AGENTIC_BROWSER_TOOL_KEY` | Shared secret matching the LibreChat side |
| `BROWSER_DEFAULT_ALLOWED_DOMAINS` | Optional global allow-list (comma-separated) |
| `BROWSER_BLOCKED_HOSTS` | Default-deny list (loopback, link-local, Azure metadata IP) |
| `BROWSER_MAX_STEPS_HARD_CAP` | Server-side hard cap, overrides per-request value if larger |

## Safety

- Default-deny list blocks `127.0.0.1`, `localhost`, `169.254.0.0/16` (Azure IMDS), `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `fd00::/8`.
- Per-request `allowed_domains` overrides the global allow-list (set-narrowing only, never widening).
- Per-request `max_steps` is capped server-side by `BROWSER_MAX_STEPS_HARD_CAP`.
- Hard wall-clock timeout per `/run` (`BROWSER_RUN_TIMEOUT_S`).
- Sensitive-data placeholders are substituted only inside the browser action
  (`page.fill`); they are never sent to the LLM.

## Cost attribution

Every browser session is tagged with `run_id` (passed in by LibreChat as
`userId:conversationId:turn:timestamp`). This propagates to the Azure
Playwright `runId`, so workspace minutes can be attributed back to a user /
agent / conversation.
