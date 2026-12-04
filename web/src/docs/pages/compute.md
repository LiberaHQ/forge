# GPU machines
Where training, evals and serving run.

The default machine is the one in `.env` (`ANCORE_GPU_SSH_HOST`). Add more:

```bash
ancore compute add big --ssh root@203.0.113.7:2222 --gpu "RTX 4090 24GB" --hourly-usd 0.40
```

That's all: the main worker (`uv run python -m ancore_worker`) starts a worker for every machine you add within a minute, restarts it if it stops, and stops it when you remove the machine. Run with `--no-pool` to start compute workers yourself (`--compute big`).

## Auto switching

All machines work as one pool:

- **Runs go to any healthy machine.** A run that doesn't name a machine is taken by whichever machine is free first, so two machines run two jobs at once.
- **A machine that's down takes nothing.** Each worker checks its machine every 30 seconds (SSH plus `nvidia-smi`) and only takes jobs while it answers.
- **Failed setup moves the run.** If a machine fails before training starts (SSH refused, setup broke), the run goes back in the queue for another machine instead of failing, up to two times. A failure after training started is refunded instead (see [Credits](/docs/credits)).
- **Serving follows a healthy machine.** Serving runs on one machine. If that machine stops answering, serving moves to another healthy one (preferring an idle one) and reloads your deployments there. While a machine serves, it leaves new jobs to idle machines.

To keep a project or a run on one machine, pin it: `ancore project settings --compute big`, or `--set compute=big` per run. Pinned runs wait for that machine. Follow-up evals run on the machine that trained the checkpoint.

The **Organization** page shows each machine: up or down, the GPU it found, and whether it's serving or which run it's on. `ancore compute list` shows the same.

> **Note**: run the worker in one place only. Two Ancore installs pointed at the same GPU machine stop each other's jobs.

## What the worker does on a machine

- Copies the trainer code and installs what's missing (never reinstalls PyTorch).
- Starts each job as a background process, follows its logs and metrics, and stores checkpoints.
- Stops a job's process when you cancel it, even if the worker restarted in between.
- Enforces `ANCORE_GPU_MAX_RUNTIME_MIN` and `ANCORE_GPU_MAX_COST_USD` per run.

Hosted harnesses, live-traffic scoring, workflows and the USDC deposit watcher run in the main worker only.

> **Warning**: Ancore doesn't rent or stop machines for you. Stop rented GPUs when you're done.

## Sharing the GPU with serving

Serving and jobs (training, evals, promotions) can run on the same GPU at the same time when there's room:

- Before a job starts on the machine that's serving, the worker reads the GPU's free memory (`nvidia-smi`) and compares it with what the job will need. If the job fits with about 1.2 GB to spare for serving's own requests, serving keeps answering while the job runs.
- What a job needs is learned: every GPU job's peak memory is measured while it runs and saved with the run (`gpu_peak_mib` in its result). The next job of the same kind and model is expected to need the most of its last five peaks plus 15%. Before anything has been measured, cautious defaults apply (about 3 GB for SFT, 6.5 GB for GRPO on a 0.6B model, more for bigger models).
- If the job doesn't fit, serving pauses for it, as before, and comes back by itself when it ends.
- If a job that shared the GPU still runs out of memory, that attempt is refunded and the run is queued again, in the same place in line, to run alone (`"exclusive": true` in its spec). Set `"exclusive": true` yourself to always give a run the whole GPU.

The Inference page says when a job is sharing the GPU.
