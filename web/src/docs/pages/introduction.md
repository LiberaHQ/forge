# Introduction
Create, train, and deploy custom AI models — from dataset preparation and fine-tuning to evaluation, inference, and production.

Ancore is one loop: put data in, fine-tune an open model, score it with evals you write in Python, ship the version that wins behind an OpenAI- and Anthropic-compatible endpoint, then use what real traffic teaches you to train the next one. Everything runs on your machines: a control plane (API, console, worker) on your laptop or a small server, and a GPU pool (one or more GPU machines the worker reaches over SSH).

## What you can do

| Step | What Ancore gives you |
|---|---|
| Data | JSONL datasets checked on upload, Python [pipelines](/docs/pipelines) that write datasets, [task files](/docs/task-files) |
| Train | [SFT](/docs/sft), [GRPO](/docs/grpo) with your grader as the reward, [distillation](/docs/distillation), [OPSD](/docs/opsd), [decision models](/docs/decision-models) |
| Evaluate | Your agent, environment and grader in [evals](/docs/evals), [judges](/docs/judges), [tools and sandboxes](/docs/tools-and-sandboxes), [your own harness](/docs/custom-harnesses) |
| Serve | [Deployments](/docs/deployments) with versions, a [gateway](/docs/gateway), [routers](/docs/routers), [online evals](/docs/online-evals) |
| Automate | [Workflows](/docs/workflows): train, evaluate, gate, approve, deploy |
| Run it | [Teams and SSO](/docs/teams), [a GPU pool](/docs/compute), [usage and statements](/docs/billing) |

## How it fits together

<!-- diagram: architecture -->

- **API** (FastAPI, Postgres, Redis): every resource, the model gateway, signed storage links.
- **Worker**: picks queued runs up and drives the GPU machine over SSH; it also serves models, hosts harnesses and advances workflows.
- **Trainer**: the code that runs on the GPU (TRL, PEFT, transformers).
- **Console**: this web app. **CLI**: `ancore`. **SDK**: `ancore_sdk` for your evals and scripts. **MCP**: read-only tools for coding agents.

> **Tip**: New here? The [quickstart](/docs/quickstart) takes you from an empty project to a deployed fine-tune.
