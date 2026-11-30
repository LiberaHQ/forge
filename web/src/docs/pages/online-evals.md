# Online evals
Score live traffic with your graders.

```bash
ancore inference online-eval story-model --grader repetition --sample-rate 0.2
ancore inference conversations story-model --scored
```

The worker scores a share of each deployment's conversations with a grader from your code bundle (no GPU needed) and saves the score with the conversation. Use the scores to watch quality, and to build training sets: `ancore datasets from-conversations --min-score 1`. Conversations under zero data retention are skipped (there is no text to score).
