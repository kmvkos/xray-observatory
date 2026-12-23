#!/bin/sh
PATH=/opt/bin:/opt/sbin:/usr/bin:/usr/sbin:/bin:/sbin
export PATH
set -u

REF="${OBS_REF:-main}"
case "$REF" in main|develop-v9) ;; *) echo "Unsupported update channel"; exit 1 ;; esac
REV="${OBS_COMMIT:-$REF}"
if [ "$REV" != "$REF" ]; then
  case "$REV" in *[!0-9a-f]*|'') echo "Invalid commit"; exit 1 ;; esac
  [ "${#REV}" = 40 ] || exit 1
fi
RAW_BASE="https://raw.githubusercontent.com/kmvkos/xray-observatory/$REV"
LOCK="/opt/var/run/xray-observatory-update.lock"
TMP="/opt/tmp/xray-observatory-update.$$"
CHECK_ONLY=0
FORCE=0

case "${1:-}" in
  --check) CHECK_ONLY=1 ;;
  --force) FORCE=1 ;;
  "") ;;
  *) echo "Usage: xray-observatory-update [--check|--force]"; exit 2 ;;
esac

mkdir -p /opt/var/run || exit 1
if ! mkdir "$LOCK" 2>/dev/null; then
  echo "Update already running: $LOCK"
  exit 1
fi

cleanup() { rm -rf "$TMP" "$LOCK"; }
trap cleanup EXIT INT TERM
mkdir -p "$TMP"

download() {
  URL="$1"; OUT="$2"
  rm -f "$OUT.part"
  if command -v curl >/dev/null 2>&1 && curl -fL --connect-timeout 15 --max-time 120 --retry 2 "$URL" -o "$OUT.part"; then
    mv "$OUT.part" "$OUT"; return $?
  fi
  if command -v wget >/dev/null 2>&1 && wget -O "$OUT.part" "$URL"; then
    mv "$OUT.part" "$OUT"; return $?
  fi
  if command -v busybox >/dev/null 2>&1 && busybox wget -O "$OUT.part" "$URL"; then
    mv "$OUT.part" "$OUT"; return $?
  fi
  rm -f "$OUT.part"
  echo "Download failed: $URL" >&2
  return 1
}

download "$RAW_BASE/VERSION" "$TMP/VERSION" || { echo "Failed to download VERSION"; exit 1; }
LATEST="$(tr -d '\r\n ' < "$TMP/VERSION")"
INSTALLED="0"
[ -r /opt/lib/xray-status/VERSION ] && INSTALLED="$(tr -d '\r\n ' < /opt/lib/xray-status/VERSION)"

# Never silently downgrade a preview to the stable channel.
case "$INSTALLED:$LATEST" in 9.*:8.*) echo "Downgrade refused; choose correct channel"; exit 1 ;; esac
echo "Installed: $INSTALLED"
echo "Latest:    $LATEST"

if [ "$CHECK_ONLY" = "1" ]; then
  [ "$INSTALLED" = "$LATEST" ] && echo "Up to date." || echo "Update available."
  exit 0
fi

if [ "$INSTALLED" = "$LATEST" ] && [ "$FORCE" != "1" ] && [ -f /opt/www/xray-status/control.html ] && [ -f /opt/www/xray-status/legacy.html ]; then
  echo "Already up to date. Use --force to reinstall."
  exit 0
fi

download "$RAW_BASE/SHA256SUMS" "$TMP/SHA256SUMS" || { echo "Failed to download SHA256SUMS"; exit 1; }
download "$RAW_BASE/package/xray-observatory.tar.gz" "$TMP/package.tar.gz" || { echo "Failed to download package"; exit 1; }

EXPECTED="$(awk '$2=="package/xray-observatory.tar.gz" {print $1; exit}' "$TMP/SHA256SUMS")"
ACTUAL="$(sha256sum "$TMP/package.tar.gz" 2>/dev/null | awk '{print $1}')"
if [ -z "$ACTUAL" ] && command -v busybox >/dev/null 2>&1; then
  ACTUAL="$(busybox sha256sum "$TMP/package.tar.gz" | awk '{print $1}')"
fi
[ -n "$EXPECTED" ] && [ "$EXPECTED" = "$ACTUAL" ] || {
  echo "Checksum mismatch."
  echo "Expected: $EXPECTED"
  echo "Actual:   $ACTUAL"
  exit 1
}

mkdir -p "$TMP/src"
tar -xzf "$TMP/package.tar.gz" -C "$TMP/src" || { echo "Failed to unpack package"; exit 1; }

SRC="$(find "$TMP/src" -maxdepth 1 -type d -name 'xray-observatory-*' | head -n 1)"
[ -n "$SRC" ] || SRC="$TMP/src"
[ -f "$SRC/install.sh" ] || { echo "install.sh not found in package"; exit 1; }

[ "$(tr -d '\r\n ' < "$SRC/VERSION")" = "$LATEST" ] || { echo "Package VERSION mismatch"; exit 1; }
download "$RAW_BASE/update.sh" "$TMP/update.sh" || exit 1
sh -n "$TMP/update.sh" || exit 1
echo "Installing $LATEST from GitHub..."
cd "$SRC" || exit 1
sh ./install.sh --yes || exit $?

# Package may contain an older updater. Always restore the current updater from GitHub.
cp "$TMP/update.sh" /opt/bin/xray-observatory-update.new || {
  echo "Installed, but failed to refresh updater."
  exit 1
}
chmod 755 /opt/bin/xray-observatory-update.new && mv /opt/bin/xray-observatory-update.new /opt/bin/xray-observatory-update || exit 1

printf "%s\n" "$REF" > /opt/etc/xray-status/update.ref || exit 1
echo "Updated successfully to $LATEST."
