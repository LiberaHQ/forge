# Gateway
One endpoint for every deployment and router, in OpenAI and Anthropic formats.

## OpenAI format

```bash
curl http://localhost:8800/v1/chat/completions -H "Authorization: Bearer $FORGE_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model": "stories/story-model", "messages": [{"role": "user", "content": "Hello"}], "stream": true}'
```

Supports streaming, `tools`/`tool_calls`, `temperature`, `top_p`, `max_tokens`, `repetition_penalty` (and `frequency_penalty`/`presence_penalty`), and `chat_template_kwargs`. `GET /v1/models` lists what you can call.

## Anthropic format

```python
import anthropic

client = anthropic.Anthropic(base_url="http://localhost:8800", api_key="<your forge key>")
msg = client.messages.create(model="stories/story-model", max_tokens=300,
                             messages=[{"role": "user", "content": "Hello"}])
```

`/v1/messages` accepts `system`, `tool_use`/`tool_result` blocks and `stream`, with the key in `x-api-key`.

## Responses

| Status | When |
|---|---|
| 503 + `Retry-After` | The deployment is loading, or serving is paused for a GPU job |
| 429 + `Retry-After` | A router's per-key rate limit |
| 404 | No deployment or router by that name |

Every response carries `X-Forge-Trace-Id`; routers add `X-Forge-Routed-To`.
