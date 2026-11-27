# GPU machines
Where training, evals and serving run.

The default machine is the one in `.env` (`FORGE_GPU_SSH_HOST`). Add more:

```bash
forge compute add big --ssh root@203.0.113.7:2222 --gpu "RTX 4090 24GB" --hourly-usd 0.40
uv run python -m forge_worker --compute big          # one worker per machine
forge project settings --compute big                 # this project's runs go there
```

Or per run: `--set compute=big`. Follow-up evals run on the machine that trained the checkpoint. `forge compute list` shows each machine and whether its worker is online.

## What the worker does on a machine

- Copies the trainer code and installs what's missing (never reinstalls PyTorch).
- Starts each job as a background process, follows its logs and metrics, and stores checkpoints.
- Stops a job's process when you cancel it, even if the worker restarted in between.
- Enforces `FORGE_GPU_MAX_RUNTIME_MIN` and `FORGE_GPU_MAX_COST_USD` per run.

Only the default worker serves models, hosts harnesses, scores live traffic and advances workflows.

> **Warning**: forge doesn't rent or stop machines for you. Stop rented GPUs when you're done.
