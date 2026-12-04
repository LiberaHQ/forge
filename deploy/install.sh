#!/usr/bin/env bash
# ancore: full server install on Ubuntu 24.04, everything run by pm2.
#
#   cd /root/forge && sudo bash deploy/install.sh
#
# Optional settings (environment variables):
#   PUBLIC_HOST      address people use (default: this server's public IP)
#   ADMIN_EMAIL      the first owner account (default: admin@ancore.local)
#   GPU_SSH_HOST, GPU_SSH_PORT, GPU_HOURLY_USD   the default GPU machine (Vast etc.)
#
# Safe to run again: it keeps an existing .env, database and admin, and restarts the apps.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO"
[ "$(id -u)" = 0 ] || { echo "run as root (sudo bash deploy/install.sh)"; exit 1; }
export DEBIAN_FRONTEND=noninteractive
say() { printf '\n\033[1;33m==> %s\033[0m\n' "$*"; }

PUBLIC_HOST="${PUBLIC_HOST:-$(curl -fsS --max-time 10 https://api.ipify.org || hostname -I | awk '{print $1}')}"
ADMIN_EMAIL="${ADMIN_EMAIL:-admin@ancore.local}"

say "Swap (so the console build fits in small RAM)"
if ! swapon --show | grep -q .; then
  fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile >/dev/null && swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

say "System packages: Postgres 16, Redis, rsync, ssh"
apt-get update -qq
apt-get install -y -qq postgresql postgresql-contrib redis-server rsync openssh-client curl ca-certificates gnupg >/dev/null
systemctl enable --now postgresql redis-server >/dev/null

say "Node 22 and pm2"
if ! command -v node >/dev/null || [ "$(node -v | cut -c2- | cut -d. -f1)" -lt 20 ]; then
  curl -fsSL https://deb.nodesource.com/setup_22.x | bash - >/dev/null
  apt-get install -y -qq nodejs >/dev/null
fi
command -v pm2 >/dev/null || npm install -g pm2 >/dev/null

say "uv (Python)"
if ! command -v uv >/dev/null; then
  curl -LsSf https://astral.sh/uv/install.sh | sh >/dev/null
fi
export PATH="$HOME/.local/bin:$PATH"

say "Database"
DB_PASS_FILE=/root/.forge-db-pass
[ -f "$DB_PASS_FILE" ] || { umask 077; openssl rand -hex 24 > "$DB_PASS_FILE"; }
DB_PASS="$(cat "$DB_PASS_FILE")"
sudo -u postgres psql -qtAc "SELECT 1 FROM pg_roles WHERE rolname='forge'" | grep -q 1 \
  || sudo -u postgres psql -qc "CREATE ROLE forge LOGIN PASSWORD '$DB_PASS'"
sudo -u postgres psql -qtAc "SELECT 1 FROM pg_database WHERE datname='forge'" | grep -q 1 \
  || sudo -u postgres createdb -O forge forge

say ".env"
if [ ! -f .env ]; then
  umask 077
  MASTER="$(python3 -c 'import base64,os;print(base64.urlsafe_b64encode(os.urandom(32)).decode())')"
  cat > .env <<ENV
ANCORE_DATABASE_URL=postgresql+psycopg://forge:$DB_PASS@localhost:5432/forge
ANCORE_REDIS_URL=redis://localhost:6379/0
ANCORE_MASTER_KEY=$MASTER
ANCORE_API_URL=http://$PUBLIC_HOST:8800
ANCORE_PUBLIC_URL=http://$PUBLIC_HOST:8800
ANCORE_CORS_ORIGINS=http://$PUBLIC_HOST:3000
ANCORE_CONSOLE_URL=http://$PUBLIC_HOST:3000
ANCORE_STORAGE_BACKEND=local
ANCORE_DEFAULT_ORG=personal
ANCORE_ACCESS_REQUESTS=true
ANCORE_LOGIN_SSO=false
ANCORE_GPU_SSH_HOST=${GPU_SSH_HOST:-}
ANCORE_GPU_SSH_PORT=${GPU_SSH_PORT:-22}
ANCORE_GPU_SSH_USER=root
ANCORE_GPU_HOURLY_USD=${GPU_HOURLY_USD:-0}
ANCORE_GPU_MAX_RUNTIME_MIN=90
ANCORE_GPU_MAX_COST_USD=1
ENV
  echo "wrote .env (secrets generated here; keep it private)"
else
  echo "keeping the existing .env"
fi

say "Python packages and database tables"
uv sync -q
uv run alembic -c api/alembic.ini upgrade head

say "First owner account"
KEY_FILE=/root/forge-admin-key.txt
if [ ! -s "$KEY_FILE" ]; then
  umask 077
  uv run python -m ancore_api.seed --email "$ADMIN_EMAIL" --org personal --key-name server-admin \
    | grep -o 'ancore_[A-Za-z0-9_-]*' > "$KEY_FILE"
  echo "admin key saved to $KEY_FILE"
  grep -q '^ANCORE_API_KEY=' .env || echo "ANCORE_API_KEY=$(cat "$KEY_FILE")" >> .env
fi

say "SSH key the worker uses to reach GPU machines"
[ -f /root/.ssh/id_ed25519 ] || ssh-keygen -q -t ed25519 -N '' -C "ancore-worker@$PUBLIC_HOST" -f /root/.ssh/id_ed25519

say "Console build"
cd web
npm ci --no-audit --no-fund --loglevel=error
NEXT_PUBLIC_ANCORE_API_URL="http://$PUBLIC_HOST:8800" npm run build
cd "$REPO"

say "pm2: API, worker, console"
pm2 startOrReload deploy/ecosystem.config.cjs --update-env
pm2 save >/dev/null
pm2 startup systemd -u root --hp /root >/dev/null 2>&1 || true

sleep 5
pm2 ls
curl -fsS --max-time 10 "http://localhost:8800/health" && echo " (API ok)"

cat <<DONE

ancore is running.
  Console:  http://$PUBLIC_HOST:3000
  API:      http://$PUBLIC_HOST:8800   (docs: /docs)
  Admin key: $KEY_FILE   (sign in to the console with it)
  Logs:     pm2 logs ancore-api | ancore-worker | ancore-console

GPU: add this server's key to your GPU machine (Vast: Account > SSH keys), then set
ANCORE_GPU_SSH_HOST / ANCORE_GPU_SSH_PORT in $REPO/.env and run: pm2 restart ancore-worker
$(cat /root/.ssh/id_ed25519.pub)
DONE
