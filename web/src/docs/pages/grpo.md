# GRPO
Reinforcement learning with your grader as the reward.

For each prompt the model writes several answers; your [grader](/docs/graders) scores each 0 to 1; the model moves toward the answers that beat their group.

```bash
ancore train run --method grpo --model Qwen/Qwen3-0.6B --train-dataset math --harness math \
  --set num_generations=4 max_completion_length=256 max_steps=50
```

Or in the console: **Training → New run → GRPO** lets you pick the base model, the prompts dataset, the code version, the grader (the reward) and the environment from your pushed code, plus steps, answers per prompt and learning rate.

## Loss variants

| Setting | Effect |
|---|---|
| `loss_type=grpo` | The original objective |
| `loss_type=dr_grpo`, `scale_rewards=false` | Dr. GRPO: no length or reward-std bias |
| `loss_type=bnpo`, `loss_type=dapo` | Token-normalised variants |
| `gspo=true` | Sequence-level importance ratios (GSPO) |
| `clip_low`, `clip_high` | Clip bounds of the importance ratio |
| `beta` | KL penalty to the starting model (0 = none, saves memory) |

## Choosing what to learn from

| Setting | Effect |
|---|---|
| `filter_truncated=true` | Answers cut off by `max_completion_length` don't count |
| `probe_samples=4 min_passrate=0.1 max_passrate=0.9` | Before training, drops prompts the model always or never solves |
| `top_entropy_quantile=0.2` | Learn only from the most uncertain 20% of tokens |
| `entropy_bonus=0.01` | Rewards keeping some uncertainty, so the policy keeps exploring |
| `max_prompt_length` | Longer prompts are left out |
| `generation_batch_size`, `steps_per_generation` | Rollout size and reuse |

## Group graders

A grader can score a prompt's answers together by defining `grade_group`. The built-in length-penalty graders use this to reward the same result in fewer words (see [graders](/docs/graders)).
