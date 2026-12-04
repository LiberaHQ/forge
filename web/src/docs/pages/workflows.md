# Workflows
Train, evaluate, check, ask you, promote and deploy, as one command.

```yaml
name: story-release
steps:
  - {name: train, type: sft, spec: {model: Qwen/Qwen3-0.6B, dataset: wp, max_steps: 125}}
  - name: baseline
    type: eval
    spec: {harness: story, dataset: story-prompts, model: Qwen/Qwen3-0.6B}
  - name: eval
    type: eval
    spec: {harness: story, dataset: story-prompts, checkpoint_id: "{{steps.train.checkpoint_id}}"}
    gate: {metric: mean_score, min: 0.8, beat: baseline}
  - {name: ship-it, type: approval, message: "Eval passed. Deploy?"}
  - {name: promote, type: promote, checkpoint_id: "{{steps.train.checkpoint_id}}"}
  - {name: deploy, type: deploy, deployment: story-model, checkpoint_id: "{{steps.train.checkpoint_id}}"}
hooks:
  on_success: [{webhook: https://example.com/hooks/ancore}]
```

```bash
ancore workflow run workflow.yaml -f
ancore workflow approve <id>
```

Or in the console: **Workflows → New workflow** opens a YAML editor with ready-made starting points (train, evaluate, ask me, deploy; does training beat the base model; GRPO then evaluate), filled in with your datasets and code. **Check** validates it, **Start** runs it. Each workflow shows its steps live; approval steps wait for **Approve** or **Reject** there.

Steps that run your code (eval, GRPO, pipelines, checks) use the project's latest pushed code when their spec has no `bundle`; pin one with `bundle: version:3`. From the CLI, `ancore workflow run` uploads the folder you run it in instead.

## Steps

| Type | What it does |
|---|---|
| `sft`, `grpo`, `distill`, `opsd`, `decision`, `eval`, `grade`, `pipeline` | Queues a run with `spec` and waits for it |
| `gate` | Checks an earlier step's result |
| `check` | Polls your own function until it says go |
| `approval` | Waits for a person (console buttons or `ancore workflow approve/reject`) |
| `promote`, `deploy` | Ships a checkpoint; deploying to an existing name adds a [version](/docs/deployments#versions-without-downtime) |

Later steps read earlier outputs: `{{steps.<name>.run_id}}`, `.checkpoint_id`, `.dataset`, `.result.mean_score`, `.deployment`.

## Gates

| Gate | Passes when |
|---|---|
| `{metric: mean_score, min: 0.8}` | The step's metric is at least 0.8 (`max` for at most) |
| `{beat: baseline, margin: 0.02}` | It beats another step's metric |
| `{field: result.rows, min: 500}` | Any output of the step: `equals`, `min`, `max`, `exists` |

## Checks

```yaml
checks:
  traffic-ok: checks:traffic_ok
```

```python
def traffic_ok(ctx):
    rate = error_rate()  # ctx.params, ctx.steps, ctx.secret("NAME")
    if rate is None:
        return {"done": False, "message": "no data yet"}
    return {"ok": rate < 0.01, "message": f"error rate {rate:.2%}"}
```

```yaml
- {name: watch, type: check, check: traffic-ok, interval: 300, timeout: 7200, spec: {bundle: "version:latest"}}
```

## Hooks and reruns

Webhooks (`on_start`, `on_step`, `on_success`, `on_failure`, `on_finish`) receive the workflow's state as JSON. `ancore workflow retry <id>` reruns a failed workflow and reuses the steps that already succeeded. Steps that run your code use the bundle uploaded by `ancore workflow run`, or `"bundle": "version:latest"` for [pushed code](/docs/projects#code-versions).
