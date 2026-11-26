# MiniMax gateway (Anthropic Messages format)

ARTEX can talk to MiniMax's agent-backend endpoint directly, without a
header-rewriting proxy in between.

## Why this needs a patch

ARTEX's Anthropic-format provider — the one in the `Norma` dependency —
authenticates with the `x-api-key` header only:

```go
// norma/llm/anthropic.go
r.Header.Set("x-api-key", p.cfg.APIKey)
```

MiniMax's agent-backend endpoint (`https://agent.minimax.io/mavis/api/v1/llm`)
authenticates with the Bearer scheme instead and rejects `x-api-key`:

```
HTTP 401 {"code":401,"message":"token is required"}
```

ARTEX's `bedrock-gateway` format does not help either: it rewrites the request
path to `/model/<id>/invoke`, which is the AWS Bedrock InvokeModel shape, not
`/v1/messages`.

The fix is a small transport wrapper in `agent/provider.go`. ARTEX already
builds its own `http.Client` for model requests, so the `Authorization` header
can be added without touching the dependency:

```go
if bearer := bearerTokenFromEnv(); bearer != "" {
    client.Transport = bearerAuthTransport{base: client.Transport, token: bearer}
}
```

The `x-api-key` header is still sent by the provider, so a gateway that wants
both schemes is served correctly.

## Configuration

| Variable | Meaning |
|---|---|
| `ARTEX_LLM_BEARER_TOKEN` | The bearer token, inline. Convenient for a local run. |
| `ARTEX_LLM_BEARER_TOKEN_FILE` | Path to a file whose first line is the token. Preferred: the secret stays out of the container environment and out of `docker inspect`, and it can be rotated without rebuilding the image. |

Set the LLM profile to the Anthropic format pointed at the gateway:

```bash
curl -X POST http://127.0.0.1:8787/api/llm \
  -H "Authorization: Bearer $ARTEX_JWT" -H 'Content-Type: application/json' \
  -d '{
        "provider": "anthropic",
        "model": "MiniMax-M3.1-Flash",
        "base_url": "https://agent.minimax.io/mavis/api/v1/llm",
        "api_key": "unused-in-bearer-mode"
      }'
```

ARTEX appends `/v1/messages` to `base_url`, so the resulting request path is
`/mavis/api/v1/llm/v1/messages`.

## Composing the token in

Mount the token read-only instead of passing it in the environment:

```yaml
services:
  artex:
    volumes:
      - ./secrets/minimax-token:/run/secrets/minimax-token:ro
    environment:
      ARTEX_LLM_BEARER_TOKEN_FILE: /run/secrets/minimax-token
```

## Token lifetime

The credential is an OAuth access token with a finite lifetime, not a static
API key. Refresh it when it expires and restart ARTEX so the provider picks
the new value up (the token is read when the provider is built):

```bash
./integrations/minimax/refresh-token.sh
docker compose up -d --force-recreate artex
```

## Verifying the integration

```bash
python3 integrations/minimax/verify-integration.py
```

Four levels, cheapest first: the credential is present and current; a direct
call to the gateway succeeds; the token is mounted inside the container; and
ARTEX's own LLM profile points at the gateway with no local proxy in between.

## Models

Both `MiniMax-M3.1-Flash` and `MiniMax-M3` are reachable through this endpoint.
ARTEX needs tool calling to drive its workers, so pick a model with native
tool use.
