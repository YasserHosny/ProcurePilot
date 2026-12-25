#!/bin/sh
# Entrypoint of every image that talks to the shared Redis. bunny.net passes configuration as
# environment variables, while redis-py wants certificate files: write them, then point REDIS_URL
# at them. The host name is checked too, because redis-py also trusts the system's public CAs and by
# default does not compare the name. Without the variables (local development, CI) it only runs the command.
set -eu

if [ -n "${REDIS_TLS_CA_B64:-}${REDIS_TLS_CERT_B64:-}${REDIS_TLS_KEY_B64:-}" ]; then
    fail() { echo "redis client: $1" >&2; exit 1; }
    case "${REDIS_URL:-}" in
        rediss://*\?*) fail "REDIS_URL must not carry its own query string" ;;
        rediss://*) ;;
        *) fail "REDIS_URL must start with rediss:// when a client certificate is set" ;;
    esac
    dir=$(mktemp -d)
    write() { # <value> <file>
        [ -n "$1" ] || fail "$2 is not set"
        (umask 077 && printf '%s' "$1" | base64 -d > "$dir/$2") || fail "$2 is not valid base64"
    }
    write "${REDIS_TLS_CA_B64:-}" ca.crt
    write "${REDIS_TLS_CERT_B64:-}" client.crt
    write "${REDIS_TLS_KEY_B64:-}" client.key
    unset REDIS_TLS_CA_B64 REDIS_TLS_CERT_B64 REDIS_TLS_KEY_B64
    export REDIS_URL="${REDIS_URL}?ssl_cert_reqs=required&ssl_check_hostname=true&ssl_ca_certs=$dir/ca.crt&ssl_certfile=$dir/client.crt&ssl_keyfile=$dir/client.key"
fi

exec "$@"
