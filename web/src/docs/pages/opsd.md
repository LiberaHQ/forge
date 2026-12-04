# On-policy self-distillation
The model learns to answer as if it had been given a hint.

The same model plays both roles. Shown a **hint** (a reference answer, a rule, a plan) it is the teacher; without it, the student.

| `mode` | What happens each step |
|---|---|
| `online` | The student answers; the hinted model scores those exact tokens; the student moves toward it (reverse KL) |
| `one_step` | The hinted model answers now; the student learns that answer |
| `offline` | Hinted answers are written once (optionally kept only if your grader passes them), then ordinary fine-tuning |
| `eval` | No training: reports the reverse KL between student and hinted teacher, and pass rates without and with the hint |

```bash
ancore train run --method opsd --model Qwen/Qwen3-0.6B --train-dataset math-hints --opsd-mode online --set max_steps=50
```

## Hints

Each row's `hint` field, or a **hinter** from `ancore.yaml` that computes it from the task:

```yaml
hinters:
  reference: {class: ancore_sdk.hinters:FieldHinter, config: {field: answer, template: "The answer is {value}."}}
```

`ancore hints materialize --hinter reference --dataset math --name math-hints` writes a hinter's hints into a dataset. To measure what a hint is worth, run an eval with `--hinter reference`: the tasks run once without and once with the hint.
