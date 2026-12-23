#!/bin/sh
PATH=/opt/bin:/opt/sbin:/usr/bin:/usr/sbin:/bin:/sbin
export PATH
set -u

REF="${OBS_REF:-}"
if [ -z "$REF" ] && [ -r /opt/etc/xray-status/update.ref ]; then REF="$(cat /opt/etc/xray-status/update.ref)"; fi
REF="${REF:-main}"
case "$REF" in main|develop-v9) ;; *) echo "Unsupported update channel"; exit 1 ;; esac
RAW_BASE="https://raw.githubusercontent.com/kmvkos/xray-observatory/$REF"
TMP="/opt/tmp/xray-observatory-bootstrap.$$"

cleanup() { rm -rf "$TMP"; }
trap cleanup EXIT INT TERM
mkdir -p "$TMP/src"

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

echo "Downloading Xray Observatory Dashboard..."
download "$RAW_BASE/SHA256SUMS" "$TMP/SHA256SUMS" || exit 1
download "$RAW_BASE/package/xray-observatory.tar.gz" "$TMP/package.tar.gz" || exit 1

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

tar -xzf "$TMP/package.tar.gz" -C "$TMP/src" || exit 1
SRC="$(find "$TMP/src" -maxdepth 1 -type d -name 'xray-observatory-*' | head -n 1)"
[ -n "$SRC" ] || SRC="$TMP/src"
[ -f "$SRC/install.sh" ] || { echo "install.sh not found"; exit 1; }

cd "$SRC" || exit 1
sh ./install.sh || exit $?
printf "%s\n" "$REF" > /opt/etc/xray-status/update.ref || exit 1

download "$RAW_BASE/update.sh" /opt/bin/xray-observatory-update.new || {
  echo "Dashboard installed, but updater download failed."
  exit 1
}
chmod 755 /opt/bin/xray-observatory-update.new && mv /opt/bin/xray-observatory-update.new /opt/bin/xray-observatory-update || exit 1

echo
echo "GitHub updater installed:"
echo "  xray-observatory-update --check"
echo "  xray-observatory-update"
