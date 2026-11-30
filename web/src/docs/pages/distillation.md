# Distillation
A stronger model writes the answers; your small model learns them.

```bash
ancore secrets put --key TEACHER_KEY
ancore train run --method distill --model Qwen/Qwen3-0.6B --train-dataset prompts \
  --teacher-url https://openrouter.ai/api/v1 --teacher-model anthropic/claude-haiku-5.5 \
  --teacher-key-secret TEACHER_KEY --teacher-system "Write vivid, complete stories."
```

The teacher answers every prompt (any OpenAI-compatible endpoint), the answers become a new dataset, and the student is fine-tuned on it. `--teacher-system` is guidance only the teacher sees; rows can also carry a per-task `teacher_hint`.
