# Self-hosting
Run the control plane yourself.

## Pieces

| Piece | Command | Port |
|---|---|---|
| API | `uv run uvicorn forge_api.main:app --port 8800` | 8800 |
| Worker | `uv run python -m forge_worker` | |
| Console | `cd web && npm run dev` | 3000 |
| Postgres 16, Redis | your package manager | |

## Configuration (`.env`)

| Variable | What |
|---|---|
| `FORGE_DATABASE_URL`, `FORGE_REDIS_URL` | Databases |
| `FORGE_MASTER_KEY` | Encrypts secrets and signs storage links |
| `FORGE_GPU_SSH_HOST`, `FORGE_GPU_SSH_PORT`, `FORGE_GPU_HOURLY_USD` | The default GPU machine |
| `FORGE_STORAGE_BACKEND=s3`, `FORGE_S3_*` | Cloudflare R2 or S3 instead of local disk |
| `FORGE_ACCESS_REQUESTS` | People can ask for an API key on the sign-in page (default on) |
| `FORGE_LOGIN_SSO`, `FORGE_GOOGLE_CLIENT_ID`, `FORGE_ALLOWED_EMAILS` | Google sign-in, shown only when `FORGE_LOGIN_SSO=true` |
| `FORGE_OIDC_*`, `FORGE_SCIM_TOKEN` | [SSO and SCIM](/docs/teams) |
| `FORGE_MONTHLY_BUDGET_USD`, `FORGE_PRICE_*` | [Budget and prices](/docs/billing) |

Database changes ship as Alembic migrations: `cd api && uv run alembic upgrade head`.
