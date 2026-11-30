# Deployments
Serve a checkpoint, or a base model, as `<project>/<name>`.

```bash
ancore checkpoints promote --run <run>
ancore inference deploy --name story-model --run <run>
ancore inference deploy --name base --model Qwen/Qwen3-0.6B      # no training needed
ancore serving start
```

The serving manager keeps one model server on the GPU machine and loads each deployment's adapter into it. A deployment is `provisioning` until loaded, then `ready`.

## Versions without downtime

```bash
ancore inference update story-model --run <newer-run>   # v2 loads next to v1; traffic moves when it's ready
ancore inference versions story-model
ancore inference update story-model --rollback 1
```

If a new version fails to load, the live one keeps serving.

## Settings

| Setting | Command |
|---|---|
| Sampling defaults (used when a request leaves them out) | `ancore inference defaults story-model --repetition-penalty 1.3 --max-tokens 400` |
| Zero data retention (keep timing and token counts only) | `ancore inference zdr story-model --on`; for every new deployment: `ancore org zdr-default --on` |
| Online eval | see [online evals](/docs/online-evals) |
| Rename | `ancore inference update story-model --rename stories-prod` |

> **Note**: The serving machine runs one base model. Deployments trained on another base model fail with a clear error.
