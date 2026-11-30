# Bring your own harness
Your environment and grader on your servers; the model and agent on forge.

Your service answers JSON `POST`s:

| Path | Body | Returns |
|---|---|---|
| `/reset` | `{episode_id, task}` | `{observation}` |
| `/step` | `{episode_id, action}` | `{observation, done}` |
| `/tools` | `{episode_id}` | `{tools: [OpenAI tool schemas]}` (optional) |
| `/call_tool` | `{episode_id, name, arguments}` | `{result}` (optional) |
| `/grade` | `{episode_id, task, params, messages, metadata}` | `{score, explanation}` |
| `/close` | `{episode_id}` | `{}` (optional) |

Point ancore at it:

```yaml
environments:
  mine: {class: forge_sdk.remote:HttpEnvironment, config: {url: https://harness.example.com, api_key_env: HARNESS_KEY}}
graders:
  mine: {class: forge_sdk.remote:HttpGrader, config: {url: https://harness.example.com, api_key_env: HARNESS_KEY}}
```

Pass `--secret HARNESS_KEY`; it's sent as `Authorization: Bearer`. Calls are retried on network errors and 5xx. To serve your own Python classes this way: `python -m forge_sdk.remote --env E --grader G --port 8090`.

## Hosted harnesses

Let ancore run it for you:

```bash
ancore harnesses create mine --env analyst --grader number --secret DB_URL
```

The worker runs your environment and grader as a service with only the named secrets; it's reachable at `<api>/v1/harnesses/<id>/h` with your ancore API key, so evals anywhere can use it with `HttpEnvironment` and `api_key_env: FORGE_API_KEY`. `ancore harnesses stop|start|delete mine`.
