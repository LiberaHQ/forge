# Usage and billing
What your runs cost and how much inference you used.

```bash
ancore billing                         # last 30 days: GPU spend by project and run type, inference usage
ancore billing statement 2026-11       # line items for a month
ancore billing statement 2026-11 --csv nov.csv
```

GPU costs are estimates: each run's minutes at its machine's hourly price. Inference lines are tokens at `ANCORE_PRICE_INPUT_PER_MTOK_USD` and `ANCORE_PRICE_OUTPUT_PER_MTOK_USD`. Ancore doesn't charge a card.

## Monthly budget

`ANCORE_MONTHLY_BUDGET_USD=20` stops new GPU runs once the month's estimate reaches it (regrades, judges and pipelines still run).
