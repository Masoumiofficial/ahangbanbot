#!/bin/sh
set -eu

if [ "$(id -u)" -eq 0 ]; then
    mkdir -p /data
    chown 10001:10001 /data
    # Fix regular files in this dedicated volume so existing SQLite DB/WAL sidecars stay writable.
    find /data -maxdepth 1 -type f -exec chown 10001:10001 -- {} +
    exec gosu 10001:10001 "$@"
fi

exec "$@"
