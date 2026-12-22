#!/bin/sh
PATH=/opt/bin:/opt/sbin:/usr/bin:/usr/sbin:/bin:/sbin
export PATH
set -eu
AUTO=0
case "${1:-}" in --yes) AUTO=1 ;; "") ;; *) echo "Usage: $0 [--yes]" >&2; exit 1 ;; esac

HERE="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
STAMP="$(date +%Y%m%d-%H%M%S)"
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

# Defaults from an existing installation when possible.
DEFAULT_IP="$(old_value ROUTER_IP)"
[ -n "$DEFAULT_IP" ] || DEFAULT_IP="$(sed -n 's/^[[:space:]]*server.bind[[:space:]]*=[[:space:]]*"\([^"]*\)".*/\1/p' /opt/etc/lighttpd-xray.conf 2>/dev/null | tail -n 1)"
[ -n "$DEFAULT_IP" ] || DEFAULT_IP="10.11.11.11"

DEFAULT_DASH_PORT="$(old_value DASHBOARD_PORT)"
[ -n "$DEFAULT_DASH_PORT" ] || DEFAULT_DASH_PORT="$(sed -n 's/^[[:space:]]*server.port[[:space:]]*=[[:space:]]*\([0-9][0-9]*\).*/\1/p' /opt/etc/lighttpd-xray.conf 2>/dev/null | tail -n 1)"
[ -n "$DEFAULT_DASH_PORT" ] || DEFAULT_DASH_PORT="1001"

METRICS_FILE=""
DETECTED_METRICS_LISTEN=""
if command -v jq >/dev/null 2>&1; then
  for f in "$CONFIG_DIR"/*.json; do
    [ -f "$f" ] || continue
    v="$(jq -r '.metrics.listen // empty' "$f" 2>/dev/null | head -n 1)"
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
DEFAULT_ACCESS="$(old_value ACCESS_LOG)"
[ -n "$DEFAULT_ACCESS" ] || DEFAULT_ACCESS="/opt/var/log/xray/access.log"

printf '\n=== Xray/XKeen Dashboard installer ===\n\n'
ROUTER_IP="$(ask 'LAN IP роутера для dashboard' "$DEFAULT_IP")"
while :; do
  DASHBOARD_PORT="$(ask 'Порт dashboard' "$DEFAULT_DASH_PORT")"
  valid_port "$DASHBOARD_PORT" && break
  echo "Некорректный порт. Допустимо 1..65535."
done
while :; do
  METRICS_PORT="$(ask 'Локальный порт Xray Metrics (127.0.0.1)' "$DEFAULT_METRICS_PORT")"
  valid_port "$METRICS_PORT" && break
  echo "Некорректный порт. Допустимо 1..65535."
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
chmod 700 "$SETTINGS_DIR" /opt/var/lib/xray-status /opt/var/lib/xray-status/staging /opt/var/lib/xray-status/backups

if command -v opkg >/dev/null 2>&1; then
  echo "\nУстановка зависимостей..."
  opkg update || { echo "Ошибка opkg update"; exit 1; }
  opkg install python3 jq lighttpd lighttpd-mod-cgi coreutils-dirname || { echo "Ошибка установки зависимостей"; exit 1; }
fi

# Re-detect metrics after jq installation.
METRICS_FILE=""
DETECTED_METRICS_LISTEN=""
for f in "$CONFIG_DIR"/*.json; do
  [ -f "$f" ] || continue
  v="$(/opt/bin/jq -r '.metrics.listen // empty' "$f" 2>/dev/null | head -n 1)"
  if [ -n "$v" ]; then
    METRICS_FILE="$f"
    DETECTED_METRICS_LISTEN="$v"
    break
  fi
done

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

# Backup current dashboard/config pieces.
for p in \
  /opt/www/xray-status \
  /opt/lib/xray-status \
  /opt/etc/lighttpd-xray.conf \
  /opt/etc/init.d/S80xray-status \
  "$SETTINGS_FILE" \
  "$TOKEN_FILE"; do
  if [ -e "$p" ]; then
    mkdir -p "$BACKUP$(dirname "$p")"
    cp -a "$p" "$BACKUP$p"
  fi
done

mkdir -p /opt/www/xray-status/cgi-bin /opt/lib/xray-status /opt/etc/init.d
cp -a "$HERE/root/opt/www/xray-status/." /opt/www/xray-status/
cp -a "$HERE/root/opt/lib/xray-status/." /opt/lib/xray-status/
cp -a "$HERE/root/opt/etc/init.d/S80xray-status" /opt/etc/init.d/S80xray-status

sed -e "s/__ROUTER_IP__/$ROUTER_IP/g" -e "s/__DASHBOARD_PORT__/$DASHBOARD_PORT/g" \
  "$HERE/lighttpd-xray.conf.template" > /opt/etc/lighttpd-xray.conf

cat > "$SETTINGS_FILE" <<CFG
ROUTER_IP='$ROUTER_IP'
DASHBOARD_PORT='$DASHBOARD_PORT'
METRICS_PORT='$METRICS_PORT'
ROUTING='$ROUTING'
ACCESS_LOG='$ACCESS_LOG'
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

chmod +x /opt/www/xray-status/cgi-bin/*.cgi /opt/lib/xray-status/*.py /opt/etc/init.d/S80xray-status

METRICS_CHANGED=0
METRICS_WAS_CREATED=0
METRICS_OLD_LISTEN="$DETECTED_METRICS_LISTEN"
TARGET_LISTEN="127.0.0.1:$METRICS_PORT"
if [ -n "$METRICS_FILE" ]; then
  echo "Обнаружен Xray Metrics: $DETECTED_METRICS_LISTEN в $METRICS_FILE"
  if [ "$DETECTED_METRICS_LISTEN" != "$TARGET_LISTEN" ]; then
    if yesno "Изменить Metrics listen на $TARGET_LISTEN?" Y; then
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
  echo "Admin token: $(cat "$TOKEN_FILE")"
  exit 1
fi

if [ "$METRICS_CHANGED" = "1" ]; then
  echo "\nMetrics-конфигурация Xray изменена."
  if XRAY_LOCATION_ASSET=/opt/etc/xray/dat /opt/sbin/xray run -test -confdir "$CONFIG_DIR"; then
    if yesno 'Перезапустить Xray/XKeen сейчас, чтобы применить Metrics?' Y; then
      /opt/sbin/xkeen -restart >/opt/var/log/xray-status-install-restart.log 2>&1 &
      echo "XKeen restart запущен в фоне. Лог: /opt/var/log/xray-status-install-restart.log"
      sleep 3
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
printf 'Admin token: %s\n' "$(cat "$TOKEN_FILE")"
printf 'Token file:  %s\n' "$TOKEN_FILE"
printf 'Backup:      %s\n' "$BACKUP"
printf '============================================================\n'

if [ "$START_OK" = "1" ]; then
  cp "$HERE/VERSION" /opt/lib/xray-status/VERSION
  echo "Установка завершена."
else
  echo "Dashboard не запустился. Диагностика:"
  echo "  cat /opt/var/log/lighttpd-xray.log"
  echo "  netstat -lntp | grep ':$DASHBOARD_PORT'"
  exit 1
fi
