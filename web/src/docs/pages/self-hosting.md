# Self-hosting
Run the control plane yourself.

## Pieces

| Piece | Command | Port |
|---|---|---|
| API | `uv run uvicorn ancore_api.main:app --port 8800` | 8800 |
| Worker | `uv run python -m ancore_worker` | |
| Console | `cd web && npm run dev` | 3000 |
| Postgres 16, Redis | your package manager | |

## Configuration (`.env`)

| Variable | What |
|---|---|
| `ANCORE_DATABASE_URL`, `ANCORE_REDIS_URL` | Databases |
| `ANCORE_MASTER_KEY` | Encrypts secrets and signs storage links |
| `ANCORE_GPU_SSH_HOST`, `ANCORE_GPU_SSH_PORT`, `ANCORE_GPU_HOURLY_USD` | The default GPU machine |
| `ANCORE_STORAGE_BACKEND=s3`, `ANCORE_S3_*` | Cloudflare R2 or S3 instead of local disk |
| `ANCORE_ACCESS_REQUESTS` | People can ask for an API key on the sign-in page (default on) |
| `ANCORE_LOGIN_SSO`, `ANCORE_GOOGLE_CLIENT_ID`, `ANCORE_ALLOWED_EMAILS` | Google sign-in, shown only when `ANCORE_LOGIN_SSO=true` |
| `ANCORE_OIDC_*`, `ANCORE_SCIM_TOKEN` | [SSO and SCIM](/docs/teams) |
| `ANCORE_MONTHLY_BUDGET_USD`, `ANCORE_PRICE_*` | [Budget and prices](/docs/billing) |

Database changes ship as Alembic migrations: `cd api && uv run alembic upgrade head`.
