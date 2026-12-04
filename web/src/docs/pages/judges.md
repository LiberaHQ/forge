# Judges
Labels for every trace, not just a score.

A judge fills in a form about each trace: "hallucinated: no", "tone: friendly", "followed_policy: yes".

```yaml
judges:
  review:
    class: ancore_sdk.judges:LLMAnnotator
    config:
      base_url: https://openrouter.ai/api/v1
      model: anthropic/claude-haiku-5.5
      api_key_env: JUDGE_API_KEY
      questions:
        - {key: hallucinated, question: "Does the answer state facts not supported by the conversation?", type: yes_no}
        - {key: tone, question: "The answer's tone", type: choice, choices: [friendly, neutral, rude]}
        - {key: quality, question: "Overall quality", type: score, scale: 10}
```

```bash
ancore judge run --judge review --run <eval> --secret JUDGE_API_KEY
ancore judge show <judge-run>
```

The result counts each label and averages scores. Write your own by subclassing `Judge` and returning a dict from `annotate(trace, params)`.
