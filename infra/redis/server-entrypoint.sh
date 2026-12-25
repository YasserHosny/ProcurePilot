#!/bin/sh
# Starts the shared Redis so that only known clients get in: TLS only, a client certificate from
# our own CA, and one ACL user per app. Refuses to start if any of that is missing (ADR-030).
set -eu
umask 077

fail() { echo "shared-redis: $1; refusing to start" >&2; exit 1; }

dir=$(mktemp -d)
write() { # <value> <file>
    [ -n "$1" ] || fail "$2 is not set"
    printf '%s' "$1" | base64 -d > "$dir/$2" 2>/dev/null || fail "$2 is not valid base64"
}
write "${REDIS_TLS_CA_B64:-}" ca.crt
write "${REDIS_TLS_CERT_B64:-}" server.crt
write "${REDIS_TLS_KEY_B64:-}" server.key
write "${REDIS_ACL_B64:-}" users.acl
unset REDIS_TLS_CA_B64 REDIS_TLS_CERT_B64 REDIS_TLS_KEY_B64 REDIS_ACL_B64

# Accept only the lines make-credentials.sh writes: the default user off, and app users with a
# password hash, one key prefix and plain command rules. Anything else (nopass in any case, a second
# prefix, a selector) stops the start.
app='user [a-z][a-z0-9-]* on #[0-9a-f]{64} resetchannels ~[a-z][a-z0-9_-]*:\* &[a-z][a-z0-9_-]*:\*( [+-][@a-z|]+)+'
[ "$(grep -c '^user default' "$dir/users.acl")" = 1 ] || fail "the ACL must hold the default user once"
grep -qx 'user default off' "$dir/users.acl" || fail "the default user is not off"
if grep -qvxE "user default off|$app" "$dir/users.acl"; then fail "the ACL has a line we do not allow"; fi

# --port 0 turns the unencrypted port off. --save "" because the container has no volume.
exec redis-server --port 0 --tls-port "${REDIS_TLS_PORT:-6379}" --bind '*' \
    --tls-ca-cert-file "$dir/ca.crt" \
    --tls-cert-file "$dir/server.crt" \
    --tls-key-file "$dir/server.key" \
    --tls-auth-clients yes \
    --aclfile "$dir/users.acl" \
    --save ''
