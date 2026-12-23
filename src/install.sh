#!/bin/sh
PATH=/opt/bin:/opt/sbin:/usr/bin:/usr/sbin:/bin:/sbin
export PATH
set -eu
AUTO=0
case "${1:-}" in --yes) AUTO=1 ;; "") ;; *) echo "Usage: $0 [--yes]" >&2; exit 1 ;; esac

case "$0" in */*) HERE="$(CDPATH= cd -- "${0%/*}" && pwd)" ;; *) HERE="$(pwd)" ;; esac
STAMP="$(date +%Y%m%d-%H%M%S)-$$"
BACKUP="/opt/var/backups/xray-status-install-$STAMP"
CONFIG_DIR="/opt/etc/xray/configs"
SETTINGS_DIR="/opt/etc/xray-status"
SETTINGS_FILE="$SETTINGS_DIR/config.env"
TOKEN_FILE="$SETTINGS_DIR/admin.token"

ask() {
  PROMPT="$1"
  DEFAULT="$2"
  if [ "$AUTO" = 1 ]; then printf "%s" "$DEFAULT"; return; fi
  printf "%s [%s]: " "$PROMPT" "$DEFAULT" >&2
  IFS= read -r ANSWER || ANSWER=""
  if [ -z "$ANSWER" ]; then
    ANSWER="$DEFAULT"
  fi
  printf '%s' "$ANSWER"
}

yesno() {
  PROMPT="$1"
  DEFAULT="${2:-Y}"
  if [ "$AUTO" = 1 ]; then [ "$DEFAULT" = Y ]; return $?; fi
  if [ "$DEFAULT" = "Y" ]; then SUFFIX="Y/n"; else SUFFIX="y/N"; fi
  printf "%s [%s]: " "$PROMPT" "$SUFFIX" >&2
  IFS= read -r ANSWER || ANSWER=""
  [ -z "$ANSWER" ] && ANSWER="$DEFAULT"
  case "$ANSWER" in y|Y|yes|YES|Yes) return 0 ;; *) return 1 ;; esac
}

valid_port() {
  case "$1" in ''|*[!0-9]*) return 1 ;; esac
  [ "$1" -ge 1 ] 2>/dev/null && [ "$1" -le 65535 ] 2>/dev/null
}

old_value() {
  KEY="$1"
  [ -r "$SETTINGS_FILE" ] || return 0
  sed -n "s/^${KEY}=//p" "$SETTINGS_FILE" | tail -n 1 | sed "s/^'//;s/'$//"
}

# Xray accepts JSONC; use the same parser as the dashboard.
metrics_listen() {
  PYTHONPATH="$HERE/root/opt/lib/xray-status" /opt/bin/python3 - "$1" <<'PYMETRICS'
import sys
from pathlib import Path
from xray_json import load
try:
    print((load(Path(sys.argv[1])).get('metrics') or {}).get('listen') or '')
except (OSError, ValueError):
    pass
PYMETRICS
}

# Defaults from an existing installation when possible.
DEFAULT_IP="$(old_value ROUTER_IP)"
[ -n "$DEFAULT_IP" ] || DEFAULT_IP="$(sed -n 's/^[[:space:]]*server.bind[[:space:]]*=[[:space:]]*"\([^"]*\)".*/\1/p' /opt/etc/lighttpd-xray.conf 2>/dev/null | tail -n 1)"
[ -n "$DEFAULT_IP" ] || DEFAULT_IP="10.11.11.11"

DEFAULT_DASH_PORT="$(old_value DASHBOARD_PORT)"
[ -n "$DEFAULT_DASH_PORT" ] || DEFAULT_DASH_PORT="$(sed -n 's/^[[:space:]]*server.port[[:space:]]*=[[:space:]]*\([0-9][0-9]*\).*/\1/p' /opt/etc/lighttpd-xray.conf 2>/dev/null | tail -n 1)"
[ -n "$DEFAULT_DASH_PORT" ] || DEFAULT_DASH_PORT="1001"

METRICS_FILE=""
DETECTED_METRICS_LISTEN=""
if [ -x /opt/bin/python3 ]; then
  for f in "$CONFIG_DIR"/*.json; do
    [ -f "$f" ] || continue
    v="$(metrics_listen "$f" 2>/dev/null)"
    if [ -n "$v" ]; then
      METRICS_FILE="$f"
      DETECTED_METRICS_LISTEN="$v"
      break
    fi
  done
fi
DEFAULT_METRICS_PORT="$(old_value METRICS_PORT)"
if [ -z "$DEFAULT_METRICS_PORT" ] && [ -n "$DETECTED_METRICS_LISTEN" ]; then
  DEFAULT_METRICS_PORT="${DETECTED_METRICS_LISTEN##*:}"
fi
[ -n "$DEFAULT_METRICS_PORT" ] || DEFAULT_METRICS_PORT="11111"

DEFAULT_ROUTING="$(old_value ROUTING)"
[ -n "$DEFAULT_ROUTING" ] || DEFAULT_ROUTING="$CONFIG_DIR/05_routing.json"
STATS_API="$(old_value STATS_API)"
ACCESS_LOG_TZ="$(old_value ACCESS_LOG_TZ)"
case "$ACCESS_LOG_TZ" in LOCAL) ;; *) ACCESS_LOG_TZ=UTC ;; esac
DEFAULT_ACCESS="$(old_value ACCESS_LOG)"
[ -n "$DEFAULT_ACCESS" ] || DEFAULT_ACCESS="/opt/var/log/xray/access.log"

printf '\n=== Xray/XKeen Dashboard installer ===\n\n'
ROUTER_IP="$(ask 'LAN IP роутера для dashboard' "$DEFAULT_IP")"
while :; do
  DASHBOARD_PORT="$(ask 'Порт dashboard' "$DEFAULT_DASH_PORT")"
  valid_port "$DASHBOARD_PORT" && break
  echo "Некорректный порт. Допустимо 1..65535."
  [ "$AUTO" = 0 ] || exit 1
done
while :; do
  METRICS_PORT="$(ask 'Локальный порт Xray Metrics (127.0.0.1)' "$DEFAULT_METRICS_PORT")"
  valid_port "$METRICS_PORT" && break
  echo "Некорректный порт. Допустимо 1..65535."
  [ "$AUTO" = 0 ] || exit 1
done
ROUTING="$(ask 'Путь к 05_routing.json' "$DEFAULT_ROUTING")"
ACCESS_LOG="$(ask 'Путь к Xray access.log' "$DEFAULT_ACCESS")"

printf '\nБудет настроено:\n'
printf '  Dashboard:     http://%s:%s/\n' "$ROUTER_IP" "$DASHBOARD_PORT"
printf '  Xray Metrics:  127.0.0.1:%s\n' "$METRICS_PORT"
printf '  Routing:       %s\n' "$ROUTING"
printf '  Access log:    %s\n\n' "$ACCESS_LOG"
if ! yesno 'Продолжить установку/обновление?' Y; then
  echo "Отменено."
  exit 1
fi

mkdir -p "$BACKUP" /opt/var/log /opt/var/run "$SETTINGS_DIR" /opt/var/lib/xray-status/staging /opt/var/lib/xray-status/backups
chmod 700 "$BACKUP" "$SETTINGS_DIR" /opt/var/lib/xray-status /opt/var/lib/xray-status/staging /opt/var/lib/xray-status/backups

if ! command -v python3 >/dev/null 2>&1 || ! command -v jq >/dev/null 2>&1 || [ ! -x /opt/sbin/lighttpd ] || ! command -v dirname >/dev/null 2>&1; then
  command -v opkg >/dev/null 2>&1 || exit 1
  echo "\nУстановка зависимостей..."
  opkg update || { echo "Ошибка opkg update"; exit 1; }
  opkg install python3 jq lighttpd lighttpd-mod-cgi coreutils-dirname || { echo "Ошибка установки зависимостей"; exit 1; }
fi

# Re-detect metrics after jq installation.
METRICS_FILE=""
DETECTED_METRICS_LISTEN=""
for f in "$CONFIG_DIR"/*.json; do
  [ -f "$f" ] || continue
  v="$(metrics_listen "$f" 2>/dev/null)"
  if [ -n "$v" ]; then
    METRICS_FILE="$f"
    DETECTED_METRICS_LISTEN="$v"
    break
  fi
done

# Backup current dashboard/config pieces.
for p in \
  /opt/www/xray-status \
  /opt/lib/xray-status \
  /opt/etc/lighttpd-xray.conf \
  /opt/etc/init.d/S80xray-status \
  /opt/etc/init.d/S81xray-observatory-history \
  "$SETTINGS_FILE" \
  "$TOKEN_FILE"; do
  if [ -e "$p" ]; then
    mkdir -p "$BACKUP$(dirname "$p")"
    cp -a "$p" "$BACKUP$p"
  fi
done

# Keep a complete backup before stopping the old service.
OLD_METRICS_FILE="$METRICS_FILE"
OLD_METRICS_CREATED=0
if [ -z "$OLD_METRICS_FILE" ]; then
  [ ! -e "$CONFIG_DIR/06_metrics.json" ] || { echo "Existing 06_metrics.json has no recognizable metrics; refusing overwrite"; exit 1; }
  OLD_METRICS_CREATED=1
fi
if [ -n "$OLD_METRICS_FILE" ]; then
  mkdir -p "$BACKUP$(dirname "$OLD_METRICS_FILE")"
  cp -a "$OLD_METRICS_FILE" "$BACKUP$OLD_METRICS_FILE"
fi
SUCCESS=0
METRICS_RESTARTED=0
rollback_install() {
  rc=$?
  trap - EXIT INT TERM
  if [ "$SUCCESS" != 1 ]; then
    echo "Installation failed; restoring dashboard from $BACKUP" >&2
    set +e
    [ ! -x /opt/etc/init.d/S81xray-observatory-history ] || /opt/etc/init.d/S81xray-observatory-history stop
    [ ! -x /opt/etc/init.d/S80xray-status ] || /opt/etc/init.d/S80xray-status stop
    for p in /opt/www/xray-status /opt/lib/xray-status /opt/etc/lighttpd-xray.conf /opt/etc/init.d/S80xray-status /opt/etc/init.d/S81xray-observatory-history "$SETTINGS_FILE" "$TOKEN_FILE"; do
      rm -rf "$p"
      [ ! -e "$BACKUP$p" ] || cp -a "$BACKUP$p" "$p"
    done
    if [ "$OLD_METRICS_CREATED" = 1 ]; then rm -f "$CONFIG_DIR/06_metrics.json"; else cp -a "$BACKUP$OLD_METRICS_FILE" "$OLD_METRICS_FILE"; fi
    [ "$METRICS_RESTARTED" = 0 ] || /opt/sbin/xkeen -restart >/opt/var/log/xray-status-install-rollback.log 2>&1
    [ ! -x /opt/etc/init.d/S80xray-status ] || /opt/etc/init.d/S80xray-status start
    [ ! -x /opt/etc/init.d/S81xray-observatory-history ] || /opt/etc/init.d/S81xray-observatory-history start
    [ "$rc" != 0 ] || rc=1
  fi
  exit "$rc"
}
trap rollback_install EXIT
trap 'exit 130' INT TERM
[ ! -x /opt/etc/init.d/S81xray-observatory-history ] || /opt/etc/init.d/S81xray-observatory-history stop
# Stop the previously installed dashboard before replacing files.
if [ -x /opt/etc/init.d/S80xray-status ]; then
  /opt/etc/init.d/S80xray-status stop 2>/dev/null || true
fi

# If an old manually-started lighttpd still owns the selected port, stop only lighttpd.
LISTENER="$(netstat -lntp 2>/dev/null | awk -v p=":$DASHBOARD_PORT" '$4 ~ p "$" {print $7; exit}')"
if [ -n "$LISTENER" ]; then
  PID="${LISTENER%%/*}"
  PROC="${LISTENER#*/}"
  echo "Порт $DASHBOARD_PORT уже занят: $LISTENER"
  case "$PROC" in
    *lighttpd*)
      if [ "$AUTO" = 1 ]; then echo "Port occupied by another lighttpd; refusing automatic stop"; exit 1; fi
      if yesno "Остановить существующий lighttpd PID $PID и заменить dashboard?" Y; then
        kill "$PID" 2>/dev/null || true
        sleep 1
      else
        echo "Выбери другой порт и запусти installer снова."
        exit 1
      fi
      ;;
    *)
      echo "Порт занят не lighttpd ($PROC). Установка остановлена, чтобы не трогать чужой сервис."
      exit 1
      ;;
  esac
fi

mkdir -p /opt/www/xray-status/cgi-bin /opt/lib/xray-status /opt/etc/init.d
cp -a "$HERE/root/opt/www/xray-status/." /opt/www/xray-status/
cp -a "$HERE/root/opt/lib/xray-status/." /opt/lib/xray-status/
cp -a "$HERE/root/opt/etc/init.d/S80xray-status" /opt/etc/init.d/S80xray-status
cp -a "$HERE/root/opt/etc/init.d/S81xray-observatory-history" /opt/etc/init.d/S81xray-observatory-history

sed -e "s/__ROUTER_IP__/$ROUTER_IP/g" -e "s/__DASHBOARD_PORT__/$DASHBOARD_PORT/g" \
  "$HERE/lighttpd-xray.conf.template" > /opt/etc/lighttpd-xray.conf

cat > "$SETTINGS_FILE" <<CFG
ROUTER_IP='$ROUTER_IP'
DASHBOARD_PORT='$DASHBOARD_PORT'
METRICS_PORT='$METRICS_PORT'
ROUTING='$ROUTING'
ACCESS_LOG='$ACCESS_LOG'
ACCESS_LOG_TZ='$ACCESS_LOG_TZ'
STATS_API='$STATS_API'
CFG
chmod 600 "$SETTINGS_FILE"

# Generate token before starting services, so it is always available even if startup fails.
if [ ! -s "$TOKEN_FILE" ]; then
  /opt/bin/python3 - <<'PY' > "$TOKEN_FILE"
import secrets
print(secrets.token_urlsafe(24))
PY
fi
chmod 600 "$TOKEN_FILE"

chmod +x /opt/www/xray-status/cgi-bin/*.cgi /opt/lib/xray-status/*.py /opt/etc/init.d/S80xray-status /opt/etc/init.d/S81xray-observatory-history

METRICS_CHANGED=0
METRICS_WAS_CREATED=0
METRICS_OLD_LISTEN="$DETECTED_METRICS_LISTEN"
TARGET_LISTEN="127.0.0.1:$METRICS_PORT"
if [ -n "$METRICS_FILE" ]; then
  echo "Обнаружен Xray Metrics: $DETECTED_METRICS_LISTEN в $METRICS_FILE"
  if [ "$DETECTED_METRICS_LISTEN" != "$TARGET_LISTEN" ]; then
    if [ "$AUTO" = 0 ] && yesno "Изменить Metrics listen на $TARGET_LISTEN?" Y; then
      mkdir -p "$BACKUP$(dirname "$METRICS_FILE")"
      cp -a "$METRICS_FILE" "$BACKUP$METRICS_FILE"
      TMP="$METRICS_FILE.xray-status-new"
      /opt/bin/jq --arg listen "$TARGET_LISTEN" '.metrics.listen = $listen' "$METRICS_FILE" > "$TMP" || { rm -f "$TMP"; echo "Не удалось изменить Metrics"; exit 1; }
      mv "$TMP" "$METRICS_FILE"
      METRICS_CHANGED=1
    else
      # Use actual existing port so dashboard does not point to a nonexistent endpoint.
      METRICS_PORT="${DETECTED_METRICS_LISTEN##*:}"
      sed -i "s/^METRICS_PORT=.*/METRICS_PORT='$METRICS_PORT'/" "$SETTINGS_FILE"
      TARGET_LISTEN="$DETECTED_METRICS_LISTEN"
    fi
  fi
else
  METRICS_FILE="$CONFIG_DIR/06_metrics.json"
  cat > "$METRICS_FILE" <<CFG
{
  "metrics": {
    "listen": "$TARGET_LISTEN"
  }
}
CFG
  METRICS_CHANGED=1
  METRICS_WAS_CREATED=1
  echo "Создан $METRICS_FILE"
fi

printf '\nПроверка конфигурации lighttpd...\n'
if ! /opt/sbin/lighttpd -tt -f /opt/etc/lighttpd-xray.conf; then
  echo "Ошибка конфигурации lighttpd. Backup: $BACKUP"
  echo "Admin token: $TOKEN_FILE"
  exit 1
fi

if [ "$METRICS_CHANGED" = "1" ]; then
  echo "\nMetrics-конфигурация Xray изменена."
  if XRAY_LOCATION_ASSET=/opt/etc/xray/dat /opt/sbin/xray run -test -confdir "$CONFIG_DIR"; then
    if yesno 'Перезапустить Xray/XKeen сейчас, чтобы применить Metrics?' Y; then
      METRICS_RESTARTED=1
      /opt/sbin/xkeen -restart >/opt/var/log/xray-status-install-restart.log 2>&1 || exit 1
    fi
  else
    echo "ОШИБКА: xray test не пройден. Xray не перезапускался."
    if [ "$METRICS_WAS_CREATED" = "1" ]; then
      rm -f "$METRICS_FILE"
      echo "Созданный Metrics-конфиг удалён (rollback)."
    elif [ -f "$BACKUP$METRICS_FILE" ]; then
      cp -a "$BACKUP$METRICS_FILE" "$METRICS_FILE"
      echo "Старый Metrics-конфиг восстановлен из backup."
      if [ -n "$METRICS_OLD_LISTEN" ]; then
        METRICS_PORT="${METRICS_OLD_LISTEN##*:}"
        sed -i "s/^METRICS_PORT=.*/METRICS_PORT='$METRICS_PORT'/" "$SETTINGS_FILE"
      fi
    fi
    echo "Backup: $BACKUP"
    exit 1
  fi
fi

printf '\nЗапуск dashboard...\n'
START_OK=1
if ! /opt/etc/init.d/S80xray-status start; then
  START_OK=0
fi

printf '\n============================================================\n'
printf 'Dashboard:   http://%s:%s/\n' "$ROUTER_IP" "$DASHBOARD_PORT"
printf 'Metrics:     http://127.0.0.1:%s/debug/vars\n' "$METRICS_PORT"
printf 'Admin token: сохранён в %s\n' "$TOKEN_FILE"
printf 'Token file:  %s\n' "$TOKEN_FILE"
printf 'Backup:      %s\n' "$BACKUP"
printf '============================================================\n'

if [ "$START_OK" = "1" ]; then
  # The listening port alone is not proof of installation: verify all delivered
  # static routes against local package bytes and confirm that the CGI executes.
  /opt/bin/python3 - "$ROUTER_IP" "$DASHBOARD_PORT" "$HERE" <<'PYHEALTH' || exit 1
import json, pathlib, sys, time, urllib.request
host, port, src = sys.argv[1:]
base = f"http://{host}:{port}"
root = pathlib.Path(src) / "root/opt/www/xray-status"
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
for attempt in range(6):
    try:
        for route, name in (("/", "index.html"), ("/control.html","control.html"), ("/legacy.html","legacy.html"), ("/control.js","control.js"), ("/control.css","control.css")):
            with opener.open(base + route, timeout=3) as r:
                if r.read() != (root / name).read_bytes():
                    raise RuntimeError(f"Incorrect content at {route}")
        request = urllib.request.Request(base + "/cgi-bin/control.cgi", data=b'{"action":"system"}', headers={"Content-Type":"application/json"})
        with opener.open(request,timeout=8) as r:
            if not json.load(r).get("ok"):
                raise RuntimeError("Control CGI failed")
        for action in ("tunnels", "flows", "metrics"):
            request = urllib.request.Request(base + "/cgi-bin/control.cgi", data=json.dumps({"action":action}).encode(), headers={"Content-Type":"application/json"})
            with opener.open(request,timeout=10) as r:
                if not json.load(r).get("ok"):
                    raise RuntimeError(f"Control CGI failed: {action}")
        print("HTTP health check OK: static routes and system/tunnels/flows/metrics CGI")
        break
    except Exception as e:
        print(f"HTTP health check {attempt+1}/6: {e}",file=sys.stderr)
        if attempt == 5: sys.exit(1)
        time.sleep(1)
PYHEALTH
  /opt/etc/init.d/S81xray-observatory-history start
  cp "$HERE/VERSION" /opt/lib/xray-status/VERSION
  SUCCESS=1
  echo "Установка завершена."
else
  echo "Dashboard не запустился. Диагностика:"
  echo "  cat /opt/var/log/lighttpd-xray.log"
  echo "  netstat -lntp | grep ':$DASHBOARD_PORT'"
  exit 1
fi
