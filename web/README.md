# forge web console

Next.js 16 (App Router) + Tailwind. Talks to the forge API from the browser.

```bash
npm install
```

```bash
npm run dev
```

Open http://localhost:3000 and log in with the `FORGE_API_KEY` from the repo's `.env`.
The API must be running on port 8800 (`uv run uvicorn forge_api.main:app --port 8800`) and must allow
this origin (`FORGE_CORS_ORIGINS`, default http://localhost:3000).

Pages: Projects, a project's Runs / Datasets / Secrets, and a run's status, live logs, checkpoints and spec.
Charts, eval traces and the compare page come in Phase 3.5.
