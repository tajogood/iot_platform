#!/bin/sh
set -eu
umask 077
if [ "$(id -u)" = 0 ]; then echo "Run as the gateway user, without sudo."; exit 1; fi
cd /usr/share/larix-edge
/usr/bin/python3 install.py
venv="$HOME/.larix-iot/runtime-@VERSION@"
if [ ! -x "$venv/bin/python" ]; then /usr/bin/python3 -m venv "$venv"; fi
if [ ! -f "$venv/.ready" ]; then
    "$venv/bin/python" -m pip install -r requirements.txt
    touch "$venv/.ready"
fi
exec "$venv/bin/python" wizard.py
