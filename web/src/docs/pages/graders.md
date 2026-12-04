# Graders
Turn a trace into a score between 0 and 1.

Write your own (subclass `Grader`) or use a ready-made one from `ancore_sdk.judges`:

| Grader | Scores |
|---|---|
| `RepetitionGrader` | Share of unique n-word phrases (catches loops) |
| `LLMJudge` | A model rates the answer against your rubric (any OpenAI-compatible endpoint) |
| `MeanGrader` | The average of several graders |
| `DecisionGrader` | A [decision model](/docs/decision-models)'s probability of "yes" for your questions |
| `BinaryLengthPenaltyGrader` | Pass/fail, minus a penalty for answers longer than the group's shortest passing one |
| `ScalarLengthPenaltyGrader` | The inner score, scaled down the same way |

```yaml
graders:
  judge:
    class: ancore_sdk.judges:LLMJudge
    config:
      base_url: https://openrouter.ai/api/v1
      model: anthropic/claude-haiku-5.5
      api_key_env: JUDGE_API_KEY
      rubric: "Is this a coherent, vivid story that fits the prompt?"
```

Pass the key with `--secret JUDGE_API_KEY`.

## Group grading

Define `grade_group(traces, params, grades)` to score several answers to the same task together. GRPO groups and evals with `--num-samples` use it.

## Decision grader

```yaml
graders:
  helpful:
    class: ancore_sdk.judges:DecisionGrader
    config: {base_url: http://localhost:8800/v1, model: stories/grader-model, api_key_env: ANCORE_API_KEY,
             questions: ["Did the assistant answer the question?"]}
```
