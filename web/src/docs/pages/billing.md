# Usage and billing
What your runs cost and how much inference you used.

```bash
forge billing                         # last 30 days: GPU spend by project and run type, inference usage
forge billing statement 2026-11       # line items for a month
forge billing statement 2026-11 --csv nov.csv
```

GPU costs are estimates: each run's minutes at its machine's hourly price. Inference lines are tokens at `FORGE_PRICE_INPUT_PER_MTOK_USD` and `FORGE_PRICE_OUTPUT_PER_MTOK_USD`. forge doesn't charge a card.

## Monthly budget

`FORGE_MONTHLY_BUDGET_USD=20` stops new GPU runs once the month's estimate reaches it (regrades, judges and pipelines still run).
