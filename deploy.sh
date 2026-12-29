#!/usr/bin/env bash
# Deploy Enterprise Incident Response to a DigitalOcean Docker Droplet.
#
# Usage:
#   ./deploy.sh DROPLET_IP               # HTTP on port 80
#   ./deploy.sh DROPLET_IP https         # HTTPS on port 443 (Let's Encrypt IP cert, auto-renewed)
#   ./deploy.sh DROPLET_IP example.com   # HTTPS on port 443 (Let's Encrypt domain cert, auto-renewed)
#
# Optional environment variables:
#   IMAGE        Docker image (default: ghcr.io/ayushpatel9165/enterprise-incident-response:latest)
#   SSH_USER     SSH user on the Droplet (default: root)
#   SSH_KEY      Path to SSH private key (optional)
#   REMOTE_DIR   App directory holding .env on the Droplet (default: /opt/eir)
#   ENV_FILE     Local .env file to upload only if remote .env does not exist yet (default: .env)
#   CERT_EMAIL   Optional email for Let's Encrypt expiry notifications
#   (In .env on the Droplet, optionally set METRICS_TOKEN, SENTRY_DSN, ALERT_WEBHOOK_URL, BACKUP_KEEP)

set -euo pipefail

IMAGE="${IMAGE:-ghcr.io/ayushpatel9165/enterprise-incident-response:latest}"
SSH_USER="${SSH_USER:-root}"
SSH_KEY="${SSH_KEY:-}"
REMOTE_DIR="${REMOTE_DIR:-/opt/eir}"
ENV_FILE="${ENV_FILE:-.env}"
CERT_EMAIL="${CERT_EMAIL:-}"
CONTAINER="eir"
VOLUME="eir-data"
CERT_DIR="/opt/eir-certs"

usage() {
  echo "Usage: $0 DROPLET_IP [https|DOMAIN]" >&2
  exit 2
}

[[ $# -ge 1 && $# -le 2 ]] || usage

DROPLET_IP="$1"
MODE="${2:-http}"

# Strict validation so arguments can safely be passed into the remote command.
valid_ipv4() {
  local ip="$1" octet
  [[ "$ip" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] || return 1
  local IFS='.'
  for octet in $ip; do
    ((10#$octet <= 255)) || return 1
  done
}
if ! valid_ipv4 "$DROPLET_IP"; then
  echo "Error: DROPLET_IP must be a valid IPv4 address (got: $DROPLET_IP)" >&2
  exit 2
fi

if [[ "$MODE" != "http" && "$MODE" != "https" ]]; then
  if [[ ! "$MODE" =~ ^[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$ ]]; then
    echo "Error: second argument must be 'https' or a valid domain name (got: $MODE)" >&2
    exit 2
  fi
fi

SSH_OPTS=(-o StrictHostKeyChecking=accept-new)
SCP_OPTS=(-o StrictHostKeyChecking=accept-new)
if [[ -n "$SSH_KEY" ]]; then
  SSH_OPTS+=(-i "$SSH_KEY")
  SCP_OPTS+=(-i "$SSH_KEY")
fi

TARGET="${SSH_USER}@${DROPLET_IP}"

echo "==> Preparing ${REMOTE_DIR} on ${TARGET}"
ssh "${SSH_OPTS[@]}" "$TARGET" "mkdir -p '$REMOTE_DIR' && chmod 700 '$REMOTE_DIR'"

# Preserve an existing remote .env on re-runs; only upload local ENV_FILE if missing.
if ssh "${SSH_OPTS[@]}" "$TARGET" "test -f '$REMOTE_DIR/.env'"; then
  echo "==> Keeping existing ${REMOTE_DIR}/.env on the Droplet"
elif [[ -f "$ENV_FILE" ]]; then
  echo "==> Uploading ${ENV_FILE} to ${REMOTE_DIR}/.env (mode 600)"
  scp "${SCP_OPTS[@]}" "$ENV_FILE" "${TARGET}:${REMOTE_DIR}/.env"
  ssh "${SSH_OPTS[@]}" "$TARGET" "chmod 600 '$REMOTE_DIR/.env'"
else
  echo "Error: no .env on the Droplet and local '${ENV_FILE}' not found." >&2
  echo "Copy .env.example to .env, fill in GEMINI_API_KEY, PINECONE_API_KEY and TAVILY_API_KEY, then re-run." >&2
  exit 1
fi

echo "==> Pulling ${IMAGE} and verifying API keys"
ssh "${SSH_OPTS[@]}" "$TARGET" "set -euo pipefail
  docker pull '$IMAGE'
  docker run --rm --env-file '$REMOTE_DIR/.env' '$IMAGE' python -m app.check_keys
"

if [[ "$MODE" == "http" ]]; then
  echo "==> Starting ${CONTAINER} over HTTP on port 80"
  ssh "${SSH_OPTS[@]}" "$TARGET" "set -euo pipefail
    docker rm -f '$CONTAINER' >/dev/null 2>&1 || true
    docker run -d --name '$CONTAINER' --restart unless-stopped \
      --env-file '$REMOTE_DIR/.env' \
      --security-opt no-new-privileges --cap-drop ALL \
      --log-opt max-size=10m --log-opt max-file=3 \
      -p 80:8000 -v '${VOLUME}:/srv/data' '$IMAGE'
  "
  APP_URL="http://${DROPLET_IP}"
else
  if [[ "$MODE" == "https" ]]; then
    CERT_FLAG="--preferred-profile shortlived --ip-address '$DROPLET_IP'"
    APP_URL="https://${DROPLET_IP}"
  else
    CERT_FLAG="-d '$MODE'"
    APP_URL="https://${MODE}"
  fi

  if [[ -n "$CERT_EMAIL" ]]; then
    if [[ ! "$CERT_EMAIL" =~ ^[^[:space:]@\'\"\\]+@[^[:space:]@\'\"\\]+\.[^[:space:]@\'\"\\]+$ ]]; then
      echo "Error: CERT_EMAIL must be a valid email address (got: $CERT_EMAIL)" >&2
      exit 2
    fi
    EMAIL_FLAG="--email '$CERT_EMAIL'"
  else
    EMAIL_FLAG="--register-unsafely-without-email"
  fi

  echo "==> Configuring Let's Encrypt TLS certificate and starting ${CONTAINER} on port 443"
  ssh "${SSH_OPTS[@]}" "$TARGET" "set -euo pipefail
    docker rm -f '$CONTAINER' >/dev/null 2>&1 || true
    if [ ! -f /etc/letsencrypt/live/eir/fullchain.pem ]; then
      docker run --rm -p 80:80 -v /etc/letsencrypt:/etc/letsencrypt certbot/certbot certonly --standalone \
        --agree-tos ${EMAIL_FLAG} --cert-name eir \
        ${CERT_FLAG}
    fi
    mkdir -p '$CERT_DIR'
    cp -L /etc/letsencrypt/live/eir/fullchain.pem /etc/letsencrypt/live/eir/privkey.pem '$CERT_DIR/'
    chown -R 10001 '$CERT_DIR'
    cat > /etc/cron.d/eir-cert <<'CRON'
17 */12 * * * root docker run --rm -p 80:80 -v /etc/letsencrypt:/etc/letsencrypt certbot/certbot renew -q; cmp -s /etc/letsencrypt/live/eir/fullchain.pem /opt/eir-certs/fullchain.pem || { cp -L /etc/letsencrypt/live/eir/fullchain.pem /etc/letsencrypt/live/eir/privkey.pem /opt/eir-certs/; chown -R 10001 /opt/eir-certs; docker restart eir; }
CRON
    chmod 644 /etc/cron.d/eir-cert
    docker run -d --name '$CONTAINER' --restart unless-stopped \
      --env-file '$REMOTE_DIR/.env' \
      --security-opt no-new-privileges --cap-drop ALL \
      --log-opt max-size=10m --log-opt max-file=3 \
      -v '${VOLUME}:/srv/data' -v '${CERT_DIR}:/certs:ro' \
      -p 443:8443 '$IMAGE' \
      uvicorn app.main:app --host 0.0.0.0 --port 8443 \
      --ssl-keyfile /certs/privkey.pem --ssl-certfile /certs/fullchain.pem
  "
fi

echo "==> Installing daily automated SQLite backup cron (/etc/cron.d/eir-backup)"
ssh "${SSH_OPTS[@]}" "$TARGET" "set -euo pipefail
  cat > /etc/cron.d/eir-backup <<'CRON'
23 2 * * * root docker exec ${CONTAINER} python -m app.backup --backup-dir /srv/data/backups --keep 14 --verify-restore >> /var/log/eir-backup.log 2>&1
CRON
  chmod 644 /etc/cron.d/eir-backup
"

echo "==> Done: ${APP_URL}"
echo ""
echo "Firewall reminder (DigitalOcean Cloud Firewall — ufw alone does not cover Docker ports):"
echo "  - Built-in login and role-based access are enabled; still restrict port 80/443 to your IP/VPN or use HTTPS."
if [[ "$MODE" != "http" ]]; then
  echo "  - Port 80 must stay reachable by Let's Encrypt for certificate issuance and renewal."
fi
echo "  - Keep SSH (port 22) reachable so the DigitalOcean Droplet Console keeps working."
echo "  - Daily SQLite backups run via /etc/cron.d/eir-backup and log to /var/log/eir-backup.log."
