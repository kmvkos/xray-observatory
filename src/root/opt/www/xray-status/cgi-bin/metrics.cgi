#!/bin/sh
PATH=/opt/bin:/opt/sbin:/usr/bin:/usr/sbin:/bin:/sbin
export PATH
exec /opt/bin/python3 /opt/lib/xray-status/control.py metrics-cgi
