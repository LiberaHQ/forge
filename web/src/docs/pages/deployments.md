# Deployments
Serve a checkpoint, or a base model, as `<project>/<name>`.

```bash
forge checkpoints promote --run <run>
forge inference deploy --name story-model --run <run>
forge inference deploy --name base --model Qwen/Qwen3-0.6B      # no training needed
forge serving start
```

The serving manager keeps one model server on the GPU machine and loads each deployment's adapter into it. A deployment is `provisioning` until loaded, then `ready`.

## Versions without downtime

```bash
forge inference update story-model --run <newer-run>   # v2 loads next to v1; traffic moves when it's ready
forge inference versions story-model
forge inference update story-model --rollback 1
```

If a new version fails to load, the live one keeps serving.

## Settings

| Setting | Command |
|---|---|
| Sampling defaults (used when a request leaves them out) | `forge inference defaults story-model --repetition-penalty 1.3 --max-tokens 400` |
| Zero data retention (keep timing and token counts only) | `forge inference zdr story-model --on`; for every new deployment: `forge org zdr-default --on` |
| Online eval | see [online evals](/docs/online-evals) |
| Rename | `forge inference update story-model --rename stories-prod` |

> **Note**: The serving machine runs one base model. Deployments trained on another base model fail with a clear error.
