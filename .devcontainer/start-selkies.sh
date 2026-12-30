#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
PROFILE_DIR="${REPO_ROOT}/.selkies-profile"
ENV_FILE="${SCRIPT_DIR}/selkies-proxy.env"
LOGO_SRC="${SCRIPT_DIR}/logo.png"
STARTPAGE_SRC="${SCRIPT_DIR}/startpage.html"
GATE_SRC="${SCRIPT_DIR}/gate.py"
APP_MGR_SRC="${SCRIPT_DIR}/app-manager"

if [ ! -f "${GATE_SRC}" ]; then
  echo "Error: missing ${GATE_SRC}"
  exit 1
fi
if [ ! -f "${APP_MGR_SRC}/app-manager.py" ] || [ ! -f "${APP_MGR_SRC}/start-desktop.sh" ]; then
  echo "Error: missing .devcontainer/app-manager/app-manager.py or start-desktop.sh"
  exit 1
fi

mkdir -p "${PROFILE_DIR}/app-manager"

# Sync custom branding assets and App Store scripts into persistent /config mount
if [ -f "${LOGO_SRC}" ]; then
  cp -f "${LOGO_SRC}" "${PROFILE_DIR}/selkies-proxy-logo.png"
fi
if [ -f "${STARTPAGE_SRC}" ]; then
  cp -f "${STARTPAGE_SRC}" "${PROFILE_DIR}/startpage.html"
fi
cp -f "${APP_MGR_SRC}/app-manager.py" "${PROFILE_DIR}/app-manager/app-manager.py"
cp -f "${APP_MGR_SRC}/start-desktop.sh" "${PROFILE_DIR}/app-manager/start-desktop.sh"
chmod +x "${PROFILE_DIR}/app-manager/start-desktop.sh" "${PROFILE_DIR}/app-manager/app-manager.py"

# Create private Docker network so Selkies can only be reached through the lock gate
docker network inspect selkies-net >/dev/null 2>&1 || docker network create selkies-net >/dev/null

# Optional runtime overrides for Selkies (transport + timezone)
EXTRA_ENV=()
if [ -n "${CLOUDFLARE_TURN_TOKEN_ID:-}" ] && [ -n "${CLOUDFLARE_TURN_API_TOKEN:-}" ]; then
  EXTRA_ENV+=(-e "SELKIES_MODE=webrtc")
  EXTRA_ENV+=(-e "SELKIES_ENABLE_DUAL_MODE=true")
  EXTRA_ENV+=(-e "SELKIES_ENABLE_CLOUDFLARE_TURN=true")
  EXTRA_ENV+=(-e "SELKIES_CLOUDFLARE_TURN_TOKEN_ID=${CLOUDFLARE_TURN_TOKEN_ID}")
  EXTRA_ENV+=(-e "SELKIES_CLOUDFLARE_TURN_API_TOKEN=${CLOUDFLARE_TURN_API_TOKEN}")
  echo "Transport: WebRTC via Cloudflare TURN (with WebSocket fallback)."
else
  EXTRA_ENV+=(-e "SELKIES_MODE=websockets")
  EXTRA_ENV+=(-e "SELKIES_ENABLE_DUAL_MODE=false")
  echo "Transport: WebSockets (add Cloudflare TURN secrets for WebRTC gaming)."
fi

if [ -n "${SELKIES_TZ:-}" ]; then
  EXTRA_ENV+=(-e "TZ=${SELKIES_TZ}")
fi

# Passcode secret overrides sent ONLY to selkies-gate
GATE_ENV=()
if [ -n "${SELKIES_PASS_HASH:-}" ]; then
  GATE_ENV+=(-e "SELKIES_PASS_HASH=${SELKIES_PASS_HASH}")
  echo "Lock gate: Using SELKIES_PASS_HASH Codespaces secret."
elif [ -n "${SELKIES_PASSWORD:-}" ]; then
  GATE_ENV+=(-e "SELKIES_PASSWORD=${SELKIES_PASSWORD}")
  echo "Lock gate: Using SELKIES_PASSWORD Codespaces secret (hashed at startup)."
elif grep -q 'PASS_HASH = "PASTE_YOUR_SHA256_HASH_HERE"' "${GATE_SRC}"; then
  echo "WARNING: No passcode set yet! Add SELKIES_PASSWORD secret (or paste SHA-256 hash into .devcontainer/gate.py)."
else
  echo "Lock gate: Using SHA-256 hash from .devcontainer/gate.py."
fi

# Replace previous containers cleanly
docker rm -f selkies-gate selkies-proxy >/dev/null 2>&1 || true

# Launch Selkies Proxy on internal network only (NO direct host port exposed)
docker run -d \
  --name selkies-proxy \
  --restart unless-stopped \
  --network selkies-net \
  --shm-size=2gb \
  --ulimit nofile=65536:65536 \
  --log-opt max-size=10m \
  --log-opt max-file=3 \
  --dns=1.1.1.1 \
  --dns=8.8.8.8 \
  --security-opt seccomp=unconfined \
  --env-file "${ENV_FILE}" \
  "${EXTRA_ENV[@]}" \
  -v "${PROFILE_DIR}:/config" \
  lscr.io/linuxserver/chrome:latest

# Launch passcode lock gate on port 3001
docker run -d \
  --name selkies-gate \
  --restart unless-stopped \
  --network selkies-net \
  --log-opt max-size=5m \
  --log-opt max-file=2 \
  -e "UPSTREAM_HOST=selkies-proxy" \
  -e "UPSTREAM_PORT=3000" \
  -e "LISTEN_PORT=3001" \
  "${GATE_ENV[@]}" \
  -v "${GATE_SRC}:/app/gate.py:ro" \
  -p 3001:3001 \
  python:3.12-alpine \
  python3 -u /app/gate.py

# Wait until both the gate and upstream Selkies are ready
echo -n "Waiting for Selkies Proxy lock gate on port 3001"
READY=0
for _ in $(seq 1 45); do
  HTTP_CODE="$(curl -sS -o /dev/null -w '%{http_code}' http://127.0.0.1:3001/__sp_ready 2>/dev/null || true)"
  if [ "${HTTP_CODE}" = "200" ]; then
    echo " ready!"
    READY=1
    break
  fi
  echo -n "."
  sleep 2
done

if [ "${READY}" -ne 1 ]; then
  echo ""
  echo "Timed out waiting for port 3001. Check logs with: docker logs selkies-gate && docker logs selkies-proxy"
  exit 1
fi

echo "Setting up desktop icons, bottom dock, and App Store..."
docker exec -u root selkies-proxy bash /config/app-manager/start-desktop.sh || {
  echo "Warning: desktop setup had an issue. Check logs inside container under /tmp/app-manager.log and /tmp/plank.log"
}
echo "Selkies Proxy is ready!"
