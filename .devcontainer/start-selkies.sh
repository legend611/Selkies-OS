#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
PROFILE_DIR="${REPO_ROOT}/.selkies-profile"
ENV_FILE="${SCRIPT_DIR}/selkies-proxy.env"
LOGO_SRC="${SCRIPT_DIR}/logo.png"
STARTPAGE_SRC="${SCRIPT_DIR}/startpage.html"

mkdir -p "${PROFILE_DIR}"

# Sync custom branding assets into persistent /config mount
if [ -f "${LOGO_SRC}" ]; then
  cp -f "${LOGO_SRC}" "${PROFILE_DIR}/selkies-proxy-logo.png"
fi
if [ -f "${STARTPAGE_SRC}" ]; then
  cp -f "${STARTPAGE_SRC}" "${PROFILE_DIR}/startpage.html"
fi

# Runtime overrides injected from optional GitHub Codespaces Secrets
EXTRA_ENV=()

if [ -n "${SELKIES_PASSWORD:-}" ]; then
  EXTRA_ENV+=(-e "CUSTOM_USER=${SELKIES_USER:-admin}")
  EXTRA_ENV+=(-e "PASSWORD=${SELKIES_PASSWORD}")
  echo "Auth: HTTP Basic Auth enabled (user: ${SELKIES_USER:-admin})."
else
  echo "Auth: Disabled — keeping port 3001 private to your GitHub account."
fi

# Enable WebRTC + Dual Mode ONLY when Cloudflare TURN secrets exist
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

# Replace any previous container cleanly
docker rm -f selkies-proxy >/dev/null 2>&1 || true

# Launch Selkies Proxy (LinuxServer Chrome + Selkies)
docker run -d \
  --name selkies-proxy \
  --restart unless-stopped \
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
  -p 3001:3000 \
  lscr.io/linuxserver/chrome:latest

# Wait until Selkies responds (200/301/302 or 401 when Basic Auth is enabled)
echo -n "Waiting for Selkies Proxy on port 3001"
for _ in $(seq 1 30); do
  HTTP_CODE="$(curl -sS -o /dev/null -w '%{http_code}' http://127.0.0.1:3001 2>/dev/null || true)"
  if [[ "${HTTP_CODE}" =~ ^(200|301|302|401)$ ]]; then
    echo " ready (HTTP ${HTTP_CODE})!"
    exit 0
  fi
  echo -n "."
  sleep 2
done

echo ""
echo "Timed out waiting for port 3001. Check logs with: docker logs -f selkies-proxy"
exit 1
