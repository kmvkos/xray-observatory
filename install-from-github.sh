#!/bin/sh
PATH=/opt/bin:/opt/sbin:/usr/bin:/usr/sbin:/bin:/sbin
export PATH
set -u

RAW_BASE="https://raw.githubusercontent.com/kmvkos/xray-observatory/main"
TMP="/opt/tmp/xray-observatory-bootstrap.$$"

cleanup() { rm -rf "$TMP"; }
trap cleanup EXIT INT TERM
mkdir -p "$TMP/src"

download() {
  URL="$1"; OUT="$2"
  if command -v wget >/dev/null 2>&1; then
    wget -q --timeout=30 --tries=2 -O "$OUT" "$URL"
  elif command -v curl >/dev/null 2>&1; then
    curl -fsSL --connect-timeout 30 "$URL" -o "$OUT"
  else
    echo "wget/curl not found"
    return 1
  fi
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

download "$RAW_BASE/update.sh" /opt/bin/xray-observatory-update || {
  echo "Dashboard installed, but updater download failed."
  exit 1
}
chmod 755 /opt/bin/xray-observatory-update

echo
echo "GitHub updater installed:"
echo "  xray-observatory-update --check"
echo "  xray-observatory-update"
