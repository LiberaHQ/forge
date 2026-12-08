# REST API
Everything the console and CLI do, over HTTP.

Authenticate with `Authorization: Bearer <key>` (or `x-api-key` on `/v1/messages`). The interactive reference with every endpoint and schema is at `<api>/docs`.

| Area | Endpoints |
|---|---|
| Projects | `GET/POST /v1/projects`, `GET/PATCH /v1/projects/{id}/settings`, `/versions` |
| Datasets | `POST /v1/projects/{id}/datasets`, `POST /v1/datasets/{id}/upload`, `/finalize`, `/preview`, `/download` |
| Runs | `POST /v1/projects/{id}/runs`, `GET /v1/runs/{id}`, `/events`, `/metrics`, `/scores`, `/traces`, `/files`, `/cancel`, `/resume`, `/continue`, `/tags` |
| Checkpoints | `GET /v1/checkpoints/{id}`, `/files`, `/attestation`, `POST /promote`, `DELETE` |
| Deployments | `POST /v1/projects/{id}/deployments`, `PATCH /v1/deployments/{id}`, `/versions`, `/usage`, `/metrics` |
| Gateway | `POST /v1/chat/completions`, `POST /v1/messages`, `POST /v1/decide`, `GET /v1/models` |
| Routers | `/v1/projects/{id}/routers`, `/v1/routers/{id}` |
| Workflows | `/v1/projects/{id}/workflows`, `/v1/workflows/{id}/approve|reject|cancel|retry` |
| Harnesses | `/v1/projects/{id}/harnesses`, `/v1/harnesses/{id}/start|stop`, `POST /v1/harnesses/{id}/h/{path}` |
| Org | `/v1/org/members`, `/invites`, `/settings`, `/secrets`, `/compute`, `/v1/keys`, `/v1/billing`, `/v1/billing/statements` |
| API keys | `/v1/keys` (yours), `/v1/org/keys` (admins: list, generate, `PATCH`, `DELETE`) |
| Key requests | `POST /v1/access-requests` (no key needed), `/{id}/status`, `/{id}/claim`; admins: `/v1/org/access-requests`, `/{id}/approve`, `/{id}/reject` |
| SCIM | `/scim/v2/Users`, `/scim/v2/ServiceProviderConfig` |
| Post-Quantum | `GET /v1/pqc/public-key`, `POST /v1/pqc/verify`, `GET /v1/projects/{id}/versions/{v}/attestation` |

Uploads and downloads use short-lived signed links, so storage credentials never leave the server.
