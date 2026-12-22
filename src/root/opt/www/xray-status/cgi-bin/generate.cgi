#!/bin/sh
export PATH="/opt/bin:/opt/sbin:/usr/bin:/usr/sbin:/bin:/sbin"
exec /opt/bin/python3 /opt/lib/xray-status/admin_backend.py generate
