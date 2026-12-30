#!/usr/bin/env bash
set -euo pipefail

export DEBIAN_FRONTEND=noninteractive

USER_NAME="abc"
HOME_DIR="/config"
APP_DIR="${HOME_DIR}/app-manager"
DESKTOP_DIR="${HOME_DIR}/Desktop"
APPS_DIR="${HOME_DIR}/.local/share/applications"
DOCK_DIR="${HOME_DIR}/.config/plank/dock1/launchers"
PCMANFM_DIR="${HOME_DIR}/.config/pcmanfm/default"
LIBFM_DIR="${HOME_DIR}/.config/libfm"
STATE_DIR="${HOME_DIR}/.app-manager"

mkdir -p "${APP_DIR}" "${DESKTOP_DIR}" "${APPS_DIR}" "${DOCK_DIR}" "${PCMANFM_DIR}" "${LIBFM_DIR}" "${STATE_DIR}"

# Install lightweight desktop icons (pcmanfm), icon-only dock (plank), compositor (xcompmgr), and helpers
MISSING=()
command -v plank >/dev/null 2>&1 || MISSING+=(plank)
command -v pcmanfm >/dev/null 2>&1 || MISSING+=(pcmanfm)
command -v xcompmgr >/dev/null 2>&1 || MISSING+=(xcompmgr)
command -v desktop-file-validate >/dev/null 2>&1 || MISSING+=(desktop-file-utils)
command -v dbus-run-session >/dev/null 2>&1 || MISSING+=(dbus-x11)
command -v gsettings >/dev/null 2>&1 || MISSING+=(libglib2.0-bin)
command -v python3 >/dev/null 2>&1 || MISSING+=(python3)
[ -d /usr/share/icons/hicolor ] || MISSING+=(hicolor-icon-theme)
command -v x-terminal-emulator >/dev/null 2>&1 || MISSING+=(xterm)

if [ "${#MISSING[@]}" -gt 0 ]; then
  echo "Installing desktop helpers: ${MISSING[*]}"
  apt-get update -qq
  apt-get install -y -qq --no-install-recommends "${MISSING[@]}"
fi

# App Store vector icon
if [ ! -f "${APP_DIR}/app-store.svg" ]; then
  cat > "${APP_DIR}/app-store.svg" <<'EOF'
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#00e5ff"/>
      <stop offset="100%" stop-color="#a855f7"/>
    </linearGradient>
  </defs>
  <rect x="8" y="8" width="112" height="112" rx="28" fill="#0b1120" stroke="url(#bg)" stroke-width="6"/>
  <path d="M64 30v42m0 0-17-17m17 17 17-17" fill="none" stroke="#00e5ff" stroke-width="9" stroke-linecap="round" stroke-linejoin="round"/>
  <path d="M34 86h60" fill="none" stroke="#10f5a8" stroke-width="9" stroke-linecap="round"/>
</svg>
EOF
fi

# Launcher script that opens the App Store in a clean standalone window
cat > "${APP_DIR}/open-app-store.sh" <<'EOF'
#!/usr/bin/env bash
URL="http://127.0.0.1:8765"
for BIN in /usr/bin/google-chrome /usr/bin/google-chrome-stable /usr/bin/chromium /usr/bin/chromium-browser; do
  if [ -x "${BIN}" ]; then
    exec "${BIN}" --app="${URL}" --no-first-run >/dev/null 2>&1
  fi
done
exec xdg-open "${URL}" >/dev/null 2>&1
EOF
chmod +x "${APP_DIR}/open-app-store.sh"

# Desktop + Dock entry for App Store
cat > "${APPS_DIR}/sp-app-store.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=App Store
Comment=Download, launch, and manage apps
Exec=/config/app-manager/open-app-store.sh
Icon=/config/app-manager/app-store.svg
Terminal=false
Categories=System;Utility;
StartupWMClass=127.0.0.1
EOF
chmod 0755 "${APPS_DIR}/sp-app-store.desktop"
cp -f "${APPS_DIR}/sp-app-store.desktop" "${DESKTOP_DIR}/sp-app-store.desktop"
chmod 0755 "${DESKTOP_DIR}/sp-app-store.desktop"

if [ ! -f "${DOCK_DIR}/00-sp-app-store.dockitem" ]; then
  cat > "${DOCK_DIR}/00-sp-app-store.dockitem" <<'EOF'
[PlankDockItemPreferences]
Launcher=file:///config/.local/share/applications/sp-app-store.desktop
EOF
fi

# Pin the browser icon once on the dock (icon-only, hover shows "Google Chrome" / browser name)
if [ ! -f "${STATE_DIR}/.browser-pinned" ]; then
  for CANDIDATE in /usr/share/applications/google-chrome.desktop /usr/share/applications/chromium.desktop /usr/share/applications/chromium-browser.desktop; do
    if [ -f "${CANDIDATE}" ]; then
      cat > "${DOCK_DIR}/01-sp-browser.dockitem" <<EOF
[PlankDockItemPreferences]
Launcher=file://${CANDIDATE}
EOF
      touch "${STATE_DIR}/.browser-pinned"
      break
    fi
  done
fi

# Dark desktop background + direct icon launching (no "execute file?" popup)
if [ ! -f "${PCMANFM_DIR}/desktop-items-0.conf" ]; then
  cat > "${PCMANFM_DIR}/desktop-items-0.conf" <<'EOF'
[*]
wallpaper_mode=color
wallpaper_common=1
desktop_bg=#070a12
desktop_fg=#f1f5f9
desktop_shadow=#000000
desktop_font=Sans 10
show_wm_menu=0
sort=name;ascending;
show_documents=0
show_trash=0
show_mounts=0
EOF
fi

if [ ! -f "${LIBFM_DIR}/libfm.conf" ]; then
  cat > "${LIBFM_DIR}/libfm.conf" <<'EOF'
[config]
quick_exec=1
single_click=0
confirm_del=1
EOF
fi

chown -R "${USER_NAME}:${USER_NAME}" "${DESKTOP_DIR}" "${APPS_DIR}" "${DOCK_DIR}" "${PCMANFM_DIR}" "${LIBFM_DIR}" "${STATE_DIR}" "${HOME_DIR}/.config/plank" "${HOME_DIR}/.config/pcmanfm" 2>/dev/null || true

# Wait for X11 display socket
LIVE_DISPLAY=""
for _ in $(seq 1 30); do
  SOCK="$(ls -1 /tmp/.X11-unix/X* 2>/dev/null | head -n 1 || true)"
  if [ -n "${SOCK}" ]; then
    LIVE_DISPLAY=":$(basename "${SOCK}" | sed 's/^X//')"
    break
  fi
  sleep 1
done

if [ -z "${LIVE_DISPLAY}" ]; then
  echo "Warning: X11 display not found; skipping dock/desktop launch."
  exit 0
fi

# Reuse live session env variables from an existing process owned by abc if present
ABC_UID="$(id -u "${USER_NAME}")"
XDG_RT="/tmp/runtime-${USER_NAME}"
DBUS_ADDR=""
XAUTH_FILE=""
for ENV_FILE in /proc/[0-9]*/environ; do
  [ -r "${ENV_FILE}" ] || continue
  PID_UID="$(stat -c '%u' "$(dirname "${ENV_FILE}")" 2>/dev/null || echo -1)"
  [ "${PID_UID}" = "${ABC_UID}" ] || continue
  if grep -qa "DISPLAY=" "${ENV_FILE}" 2>/dev/null; then
    VAL_RT="$(tr '\0' '\n' < "${ENV_FILE}" | sed -n 's/^XDG_RUNTIME_DIR=//p' | head -n 1 || true)"
    VAL_DBUS="$(tr '\0' '\n' < "${ENV_FILE}" | sed -n 's/^DBUS_SESSION_BUS_ADDRESS=//p' | head -n 1 || true)"
    VAL_XA="$(tr '\0' '\n' < "${ENV_FILE}" | sed -n 's/^XAUTHORITY=//p' | head -n 1 || true)"
    [ -n "${VAL_RT}" ] && XDG_RT="${VAL_RT}"
    [ -n "${VAL_DBUS}" ] && DBUS_ADDR="${VAL_DBUS}"
    [ -n "${VAL_XA}" ] && XAUTH_FILE="${VAL_XA}"
    [ -n "${DBUS_ADDR}" ] && break
  fi
done
mkdir -p "${XDG_RT}"
chown "${USER_NAME}:${USER_NAME}" "${XDG_RT}" 2>/dev/null || true

RUN_ENV=(
  "HOME=${HOME_DIR}"
  "USER=${USER_NAME}"
  "LOGNAME=${USER_NAME}"
  "DISPLAY=${LIVE_DISPLAY}"
  "XDG_RUNTIME_DIR=${XDG_RT}"
)
[ -n "${DBUS_ADDR}" ] && RUN_ENV+=("DBUS_SESSION_BUS_ADDRESS=${DBUS_ADDR}")
[ -n "${XAUTH_FILE}" ] && RUN_ENV+=("XAUTHORITY=${XAUTH_FILE}")

# Configure Plank once: bottom position, always visible, icon-only, hover tooltips on
if [ ! -f "${STATE_DIR}/.plank-configured" ]; then
  runuser -u "${USER_NAME}" -- env "${RUN_ENV[@]}" dbus-run-session -- bash -c '
    gsettings set net.launchpad.plank.dock.settings:/net/launchpad/plank/docks/dock1/ position "bottom" 2>/dev/null || true
    gsettings set net.launchpad.plank.dock.settings:/net/launchpad/plank/docks/dock1/ hide-mode "none" 2>/dev/null || true
    gsettings set net.launchpad.plank.dock.settings:/net/launchpad/plank/docks/dock1/ icon-size 48 2>/dev/null || true
    gsettings set net.launchpad.plank.dock.settings:/net/launchpad/plank/docks/dock1/ zoom-enabled true 2>/dev/null || true
    gsettings set net.launchpad.plank.dock.settings:/net/launchpad/plank/docks/dock1/ zoom-percent 120 2>/dev/null || true
    gsettings set net.launchpad.plank.dock.settings:/net/launchpad/plank/docks/dock1/ tooltips-enabled true 2>/dev/null || true
  ' >/dev/null 2>&1 || true
  touch "${STATE_DIR}/.plank-configured"
  chown "${USER_NAME}:${USER_NAME}" "${STATE_DIR}/.plank-configured" 2>/dev/null || true
fi

# Start lightweight compositor (gives Plank clean transparent rounded edges on Xvfb)
if ! pgrep -x xcompmgr >/dev/null 2>&1; then
  setsid runuser -u "${USER_NAME}" -- env "${RUN_ENV[@]}" xcompmgr -n </dev/null >/tmp/xcompmgr.log 2>&1 &
  sleep 0.5
fi

# Start PCManFM desktop layer (shows app icons when windows are minimized/closed)
if ! pgrep -f 'pcmanfm --desktop' >/dev/null 2>&1; then
  setsid runuser -u "${USER_NAME}" -- env "${RUN_ENV[@]}" pcmanfm --desktop </dev/null >/tmp/pcmanfm.log 2>&1 &
  sleep 0.5
fi

# Start Plank dock (icon-only bottom dock, shows app name on hover)
if ! pgrep -x plank >/dev/null 2>&1; then
  setsid runuser -u "${USER_NAME}" -- env "${RUN_ENV[@]}" plank </dev/null >/tmp/plank.log 2>&1 &
  sleep 0.5
fi

# Start local App Store backend (listens strictly on 127.0.0.1:8765 inside the container)
if ! pgrep -f '/config/app-manager/app-manager.py' >/dev/null 2>&1; then
  setsid python3 -u "${APP_DIR}/app-manager.py" </dev/null >/tmp/app-manager.log 2>&1 &
fi

echo "Desktop icons, Plank dock, and App Store started on DISPLAY=${LIVE_DISPLAY}."
