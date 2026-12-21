#!/usr/bin/env bash
set -euo pipefail

# Boot order for the Iris bot host:
#   1. Start Docker and the redroid container.
#   2. Connect adb to the redroid instance.
#   3. Start the Iris Android app/service.
#   4. Wait until Iris listens on Android port 3000.
#   5. Restart the Python bot systemd service.
#
# Common override examples:
#   CONTAINER=redroid bash bots/start_redroid2_iris.sh
#   IRIS_PACKAGE=com.example.iris bash bots/start_redroid2_iris.sh
#   IRIS_ACTIVITY=com.example.iris/.MainActivity bash bots/start_redroid2_iris.sh
#   IRIS_SERVICE_COMPONENT=com.example.iris/.IrisService bash bots/start_redroid2_iris.sh
#   IRIS_START_CMD='am start-foreground-service -n com.example.iris/.IrisService' bash bots/start_redroid2_iris.sh

CONTAINER="${CONTAINER:-redroid2}"
ADB_TARGET="${ADB_TARGET:-127.0.0.1:5556}"
ANDROID_IRIS_PORT="${ANDROID_IRIS_PORT:-3000}"
HOST_IRIS_URL="${HOST_IRIS_URL:-http://127.0.0.1:3001}"
BOT_SERVICE="${BOT_SERVICE:-iris2.service}"
WAIT_SECONDS="${WAIT_SECONDS:-60}"
RESTART_BOT_SERVICE="${RESTART_BOT_SERVICE:-1}"

# Optional Android-side start settings.
IRIS_PACKAGE="${IRIS_PACKAGE:-}"
IRIS_ACTIVITY="${IRIS_ACTIVITY:-}"
IRIS_SERVICE_COMPONENT="${IRIS_SERVICE_COMPONENT:-}"
IRIS_START_CMD="${IRIS_START_CMD:-}"

log() {
  printf '[%s] %s\n' "$(date +%H:%M:%S)" "$*"
}

die() {
  log "ERROR: $*"
  exit 1
}

have() {
  command -v "$1" >/dev/null 2>&1
}

docker_cmd() {
  if docker ps >/dev/null 2>&1; then
    docker "$@"
  else
    sudo docker "$@"
  fi
}

require_command() {
  have "$1" || die "Missing command: $1"
}

wait_for_container() {
  local running=""
  local i

  for i in $(seq 1 "$WAIT_SECONDS"); do
    running="$(docker_cmd inspect -f '{{.State.Running}}' "$CONTAINER" 2>/dev/null || true)"
    if [ "$running" = "true" ]; then
      log "Docker container is running: $CONTAINER"
      return 0
    fi
    sleep 1
  done

  docker_cmd ps -a || true
  die "Container did not become running: $CONTAINER"
}

connect_adb() {
  local state=""
  local i

  log "Starting adb server..."
  adb start-server >/dev/null

  log "Connecting adb: $ADB_TARGET"
  adb connect "$ADB_TARGET" >/dev/null || true

  for i in $(seq 1 "$WAIT_SECONDS"); do
    state="$(adb -s "$ADB_TARGET" get-state 2>/dev/null || true)"
    if [ "$state" = "device" ]; then
      log "ADB connected: $ADB_TARGET"
      return 0
    fi
    adb connect "$ADB_TARGET" >/dev/null || true
    sleep 1
  done

  adb devices || true
  die "ADB device is not ready: $ADB_TARGET"
}

find_iris_package() {
  local packages=""
  local match=""

  if [ -n "$IRIS_PACKAGE" ]; then
    printf '%s\n' "$IRIS_PACKAGE"
    return 0
  fi

  packages="$(adb -s "$ADB_TARGET" shell pm list packages 2>/dev/null \
    | tr -d '\r' \
    | sed 's/^package://')"

  match="$(printf '%s\n' "$packages" | grep -Ei 'iris' | head -n 1 || true)"
  if [ -n "$match" ]; then
    printf '%s\n' "$match"
    return 0
  fi

  printf '%s\n' "$packages" | grep -Ei 'bot' | grep -Evi '^com\.kakao\.talk$' | head -n 1 || true
}

start_iris_control() {
  local pkg=""

  if [ -n "$IRIS_START_CMD" ]; then
    log "Starting Iris with IRIS_START_CMD..."
    adb -s "$ADB_TARGET" shell "$IRIS_START_CMD" >/dev/null
    return 0
  fi

  if [ -n "$IRIS_SERVICE_COMPONENT" ]; then
    log "Starting Iris service component: $IRIS_SERVICE_COMPONENT"
    adb -s "$ADB_TARGET" shell am start-foreground-service -n "$IRIS_SERVICE_COMPONENT" >/dev/null 2>&1 \
      || adb -s "$ADB_TARGET" shell am startservice -n "$IRIS_SERVICE_COMPONENT" >/dev/null
    return 0
  fi

  if [ -n "$IRIS_ACTIVITY" ]; then
    log "Starting Iris activity: $IRIS_ACTIVITY"
    adb -s "$ADB_TARGET" shell am start -n "$IRIS_ACTIVITY" >/dev/null
    return 0
  fi

  pkg="$(find_iris_package)"
  if [ -z "$pkg" ]; then
    log "Could not auto-detect Iris package. Set IRIS_PACKAGE, IRIS_ACTIVITY, IRIS_SERVICE_COMPONENT, or IRIS_START_CMD."
    return 0
  fi

  log "Launching Iris package: $pkg"
  adb -s "$ADB_TARGET" shell monkey -p "$pkg" -c android.intent.category.LAUNCHER 1 >/dev/null
}

android_port_is_open() {
  adb -s "$ADB_TARGET" shell ss -ltnp 2>/dev/null \
    | tr -d '\r' \
    | awk -v port=":$ANDROID_IRIS_PORT" '$4 ~ port "$" { found = 1 } END { exit !found }'
}

wait_for_iris_port() {
  local i

  log "Waiting for Iris Android port: $ANDROID_IRIS_PORT"
  for i in $(seq 1 "$WAIT_SECONDS"); do
    if android_port_is_open; then
      log "Iris is listening inside Android on port $ANDROID_IRIS_PORT"
      return 0
    fi
    sleep 1
  done

  adb -s "$ADB_TARGET" shell ss -ltnp || true
  die "Iris Android port did not open: $ANDROID_IRIS_PORT"
}

check_host_endpoint() {
  log "Checking host Iris endpoint: $HOST_IRIS_URL"
  if curl -sS --max-time 3 -o /dev/null "$HOST_IRIS_URL/query" >/dev/null 2>&1 \
    || curl -sS --max-time 3 -o /dev/null "$HOST_IRIS_URL" >/dev/null 2>&1; then
    log "Host endpoint is reachable: $HOST_IRIS_URL"
    return 0
  fi

  log "Host endpoint check did not return cleanly. Continuing because Android port is open."
}

restart_bot_service() {
  if [ "$RESTART_BOT_SERVICE" != "1" ] || [ -z "$BOT_SERVICE" ]; then
    log "Skipping bot service restart."
    return 0
  fi

  log "Restarting bot service: $BOT_SERVICE"
  sudo systemctl restart "$BOT_SERVICE"
  sudo systemctl status "$BOT_SERVICE" --no-pager -l || true
}

main() {
  require_command docker
  require_command adb
  require_command curl

  if have systemctl; then
    log "Starting Docker service..."
    sudo systemctl start docker || true
  fi

  log "Starting redroid container: $CONTAINER"
  docker_cmd start "$CONTAINER" >/dev/null
  wait_for_container

  connect_adb
  start_iris_control
  wait_for_iris_port
  check_host_endpoint
  restart_bot_service

  log "Startup sequence complete."
}

main "$@"
