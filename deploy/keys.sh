#!/bin/bash
# On the server, started by deploy/keys.ps1: puts NAME=value lines into backend/.env and says only the names
set -euo pipefail
umask 077
cd "$(dirname "$0")/../backend"
touch .env
while IFS= read -r line || [[ -n "$line" ]]; do
    line="${line%$'\r'}"; line="${line#$'\xef\xbb\xbf'}"; name="${line%%=*}"
    [[ "$name" =~ ^(SNOWFLAKE|ALPACA|CORE|FRACTIONAL|INVESTOR|TRADER)_[A-Z_]+$ && "$name" != SNOWFLAKE_ENV_FILE && -n "${line#*=}" ]] || continue
    { grep -v "^$name=" .env || true; printf '%s\n' "$line"; } > .env.new
    mv .env.new .env
    echo "$name is on the server"
done
