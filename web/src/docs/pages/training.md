# Training overview
Every way to train in Ancore, and the options they share.

| Method | `--method` | Learns from |
|---|---|---|
| [Supervised fine-tuning](/docs/sft) | `sft` | Example answers |
| [GRPO](/docs/grpo) | `grpo` | Your grader's scores on the model's own answers |
| [Distillation](/docs/distillation) | `distill` | A stronger teacher model's answers |
| [OPSD](/docs/opsd) | `opsd` | Itself, shown a hint |
| [Decision models](/docs/decision-models) | `decision` | Labels |

All methods train a LoRA adapter on an open base model (`--model Qwen/Qwen3-0.6B`). The run spec takes any trainer field with `--set key=value` or `--config spec.json`.

## Shared options

| Option | CLI | What it does |
|---|---|---|
| Warm start | `--from-checkpoint <id>`, `--from-hf repo@rev` | Keep training an adapter (private Hugging Face repos: `--secret HF_TOKEN`) |
| More steps | `ancore train continue <run> --steps 50` | A new run that resumes a finished one with the same settings |
| Mixtures | `--mix other:200`, `--set mixture=proportional` | Several datasets, by row count or weight |
| Curriculum | `--in-order` | Keep dataset order instead of shuffling |
| Schedule | `--lr-schedule cosine\|linear\|constant\|inverse_sqrt`, `--set min_lr_ratio=0.1 weight_decay=0.01` | Learning-rate shape |
| Held-out loss | `--eval-every 25`, `--set eval_before_train=true` | Loss on rows training never sees |
| Step checkpoints | `--keep-checkpoints 3` | Kept, stored and each evaluated if the run has an eval |
| TensorBoard | `--tensorboard`, then `ancore train tensorboard <run> -f` | Event files synced while training runs |
| Secrets | `--secret NAME` | Passed to the trainer only |
| Machine | `--set compute=big` | Which [GPU machine](/docs/compute) runs it |

## Evaluate automatically

Add `--eval-dataset` with `--harness` (or `--agent/--env/--grader`) and the final checkpoint is evaluated as soon as training finishes.

## Waiting in the queue

Runs wait for a free GPU machine. A queued run shows its place and an estimated start, like "2nd in line · about 6 min", in the run list and on its page. The estimate uses how long your recent runs of each kind took and how far along the running ones are; it says "waiting for a GPU machine to come up" when none is answering. API: `GET /v1/projects/{id}/queue`.

## Limits

Each run stops if it passes `ANCORE_GPU_MAX_RUNTIME_MIN` or its cost estimate passes `ANCORE_GPU_MAX_COST_USD`. A [monthly budget](/docs/billing) stops new runs once reached. Checkpoints are saved every 25 steps, so a stopped GPU resumes where it left off.
