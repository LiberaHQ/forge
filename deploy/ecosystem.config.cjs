// pm2 apps for a ancore server: pm2 startOrReload deploy/ecosystem.config.cjs
const path = require("path");
const repo = path.resolve(__dirname, "..");
const uv = process.env.HOME + "/.local/bin/uv";

module.exports = {
  apps: [
    {
      name: "ancore-api",
      cwd: repo,
      script: uv,
      args: "run uvicorn ancore_api.main:app --host 0.0.0.0 --port 8800 --proxy-headers",
      interpreter: "none",
      max_memory_restart: "600M",
    },
    {
      name: "ancore-worker",
      cwd: repo,
      script: uv,
      args: "run python -m ancore_worker",
      interpreter: "none",
      restart_delay: 10000, // the GPU machine may be off; don't spin
      env: { PYTHONUNBUFFERED: "1" },
    },
    {
      name: "ancore-console",
      cwd: path.join(repo, "web"),
      script: "node_modules/next/dist/bin/next",
      args: "start -H 0.0.0.0 -p 3000",
      interpreter: "node",
      max_memory_restart: "500M",
    },
  ],
};
