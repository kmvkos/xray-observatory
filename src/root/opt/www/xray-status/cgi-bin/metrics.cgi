#!/bin/sh
PATH=/opt/bin:/opt/sbin:/usr/bin:/usr/sbin:/bin:/sbin
export PATH

CONFIG="/opt/etc/xray-status/config.env"
[ -r "$CONFIG" ] && . "$CONFIG"

ROUTING="${ROUTING:-/opt/etc/xray/configs/05_routing.json}"
METRICS_PORT="${METRICS_PORT:-11111}"
METRICS_URL="http://127.0.0.1:${METRICS_PORT}/debug/vars"

echo "Content-Type: application/json"
echo "Cache-Control: no-store"
echo ""

if [ ! -r "$ROUTING" ]; then
    echo '{"error":"routing config not readable","observatory":{},"costs":[]}'
    exit 0
fi

DATA="$(curl -fsS --max-time 4 "$METRICS_URL" 2>/dev/null || wget -qO- "$METRICS_URL" 2>/dev/null)"
if [ -z "$DATA" ]; then echo '{"error":"xray metrics unavailable","observatory":{},"costs":[]}'; exit 0; fi
printf "%s" "$DATA" | /opt/bin/jq --slurpfile routing "$ROUTING" '
{
  observatory: (.observatory // {}),
  costs: [
    $routing[0].routing.balancers[]?
    | select(.strategy.type == "leastLoad")
    | (.strategy.settings.costs // [])[]
  ]
}
' 2>/dev/null || echo '{"error":"xray metrics unavailable","observatory":{},"costs":[]}'
