# Data pipelines
Python that writes a dataset, run by the platform.

Register a function in `forge.yaml`; it receives a context and yields rows.

```yaml
pipelines:
  make-stories: pipelines:make_stories
```

```python
def make_stories(ctx):
    for row in ctx.read("story-prompts"):          # an input dataset
        if len(row["prompt"]) > ctx.params.get("min_len", 10):
            yield {"prompt": row["prompt"], "completion": write_story(row["prompt"], ctx.secret("API_KEY"))}
```

```bash
forge pipelines run make-stories --output stories-v2 --input story-prompts --param min_len=20 --secret API_KEY
```

The worker runs it in its own process (no GPU, only the secrets you pass), checks every row like an upload and saves the output dataset. Use `--overwrite` to replace an existing one. A pipeline run's output is available to [workflows](/docs/workflows) as `{{steps.<name>.dataset}}`.
