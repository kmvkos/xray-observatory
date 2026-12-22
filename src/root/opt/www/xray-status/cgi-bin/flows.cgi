#!/bin/sh
PATH=/opt/bin:/opt/sbin:/usr/bin:/bin:/sbin
export PATH

CONFIG="/opt/etc/xray-status/config.env"
[ -r "$CONFIG" ] && . "$CONFIG"
ACCESS_LOG="${ACCESS_LOG:-/opt/var/log/xray/access.log}"

echo "Content-Type: application/json"
echo "Cache-Control: no-store"
echo ""

if [ ! -r "$ACCESS_LOG" ]; then
    echo '[]'
    exit 0
fi

tail -n 2000 "$ACCESS_LOG" | awk '
$3 == "from" && $5 == "accepted" && $8 == "->" {
    src = $4
    pos = index(src, ":")
    source_ip = substr(src, 1, pos - 1)
    source_port = substr(src, pos + 1)
    pd = $6
    pos2 = index(pd, ":")
    protocol = substr(pd, 1, pos2 - 1)
    destination = substr(pd, pos2 + 1)
    outbound = $9
    sub(/\]$/, "", outbound)
    printf "%s\t%s\t%s\t%s\t%s\t%s\t%s\n", $1, $2, source_ip, source_port, protocol, destination, outbound
}
' | /opt/bin/jq -Rsc '
[
    split("\n")[]
    | select(length > 0)
    | split("\t")
    | {date: .[0], time: .[1], source_ip: .[2], source_port: .[3], protocol: .[4], destination: .[5], outbound: .[6]}
]
'
