#!/usr/bin/env bash
# Makes the certificates, passwords and ACL of the shared Redis (ADR-030, runbook §7.2).
#
#   make-credentials.sh <dir> init                    # own CA, and a server certificate for localhost
#   make-credentials.sh <dir> server-address <host>.. # server certificate for these names or IPs too
#   make-credentials.sh <dir> add-app <name> <prefix> # one app: its certificate, password, ACL user
#
# <dir> must be outside any git checkout. Values are written to files, never printed. Paste
# <dir>/redis.env into the shared-redis container and <dir>/<name>.env into that app's containers.
set -euo pipefail
umask 077

die() { echo "$1" >&2; exit 1; }
[ $# -ge 2 ] || die "usage: $0 <dir> init | server-address <host>... | add-app <name> <key-prefix>"
dir=$1 action=$2
days=730

mkdir -p "$dir"
cd "$dir"
if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    die "$dir is inside a git checkout; choose a directory outside it"
fi

b64() { base64 < "$1" | tr -d '\r\n'; }

issue() { # <file-name> <common-name> <serverAuth|clientAuth> [<subjectAltName>]
    printf '%s\n' '[req]' 'distinguished_name=dn' 'prompt=no' '[dn]' "CN=$2" \
        '[ext]' 'basicConstraints=critical,CA:FALSE' "extendedKeyUsage=critical,$3" > "$1.cnf"
    if [ -n "${4:-}" ]; then echo "subjectAltName=$4" >> "$1.cnf"; fi
    openssl req -new -newkey rsa:3072 -nodes -config "$1.cnf" -keyout "$1.key" -out "$1.csr" 2>/dev/null
    openssl x509 -req -in "$1.csr" -CA ca.crt -CAkey ca.key -CAcreateserial -days "$days" \
        -extfile "$1.cnf" -extensions ext -out "$1.crt" 2>/dev/null
    rm -f "$1.csr" "$1.cnf"
}

issue_server() { # <host>...: clients check that the host they connect to is one of these
    local host names="DNS:localhost"
    for host in "$@"; do
        if [[ $host =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ || $host =~ ^[0-9a-f]*:[0-9a-f:]+$ ]]; then
            names+=",IP:$host"
        elif [[ $host =~ ^[a-z0-9]([a-z0-9.-]*[a-z0-9])?$ ]]; then
            names+=",DNS:$host"
        else
            die "not a host name or IP address: $host"
        fi
    done
    issue server shared-redis serverAuth "$names"
}

write_server_env() {
    {
        echo "REDIS_TLS_CA_B64=$(b64 ca.crt)"
        echo "REDIS_TLS_CERT_B64=$(b64 server.crt)"
        echo "REDIS_TLS_KEY_B64=$(b64 server.key)"
        echo "REDIS_ACL_B64=$(b64 users.acl)"
    } > redis.env
}

case $action in
init)
    [ ! -e ca.key ] || die "$dir already holds a CA; use a new directory to start over"
    printf '%s\n' '[req]' 'distinguished_name=dn' 'prompt=no' 'x509_extensions=ext' '[dn]' \
        'CN=shared-redis CA' '[ext]' 'basicConstraints=critical,CA:TRUE' \
        'keyUsage=critical,keyCertSign,cRLSign' > ca.cnf
    openssl req -x509 -newkey rsa:3072 -nodes -config ca.cnf -days "$days" \
        -keyout ca.key -out ca.crt 2>/dev/null
    rm -f ca.cnf
    issue_server
    echo 'user default off' > users.acl
    write_server_env
    echo "Done. Now run add-app for each app. Keep ca.key here only; no container needs it."
    ;;
server-address)
    [ $# -ge 3 ] || die "usage: $0 <dir> server-address <host>..."
    [ -e ca.key ] || die "run init first"
    issue_server "${@:3}"
    write_server_env
    echo "Done. redis.env changed: update the shared-redis container. The apps' files stay valid."
    ;;
add-app)
    [ $# -eq 4 ] || die "usage: $0 <dir> add-app <name> <key-prefix>"
    name=$3 prefix=$4
    [ -e ca.key ] || die "run init first"
    [[ $name =~ ^[a-z][a-z0-9-]*$ ]] || die "the name may hold a-z, 0-9 and - only"
    case $name in ca | server | redis | default) die "$name is a reserved name" ;; esac
    [[ $prefix =~ ^[a-z][a-z0-9_-]*:$ ]] || die "the key prefix must look like rq: (ends with a colon)"
    if grep -q "^user $name " users.acl; then die "$name already exists"; fi
    if grep -qF " ~$prefix* " users.acl; then die "another app already owns the prefix $prefix"; fi
    issue "$name" "$name" clientAuth
    password=$(openssl rand -hex 32)
    hash=$(printf '%s' "$password" | openssl dgst -sha256 -r | cut -d' ' -f1)
    # No admin or dangerous commands, no way to list other apps' keys, and Lua only through
    # EVALSHA, which RQ needs; EVAL and SCRIPT DEBUG stay refused.
    extra=
    if [ "$prefix" = rq: ]; then
        # RQ reads the Redis version and, from 6.2 on, takes jobs with BLMOVE, which survives a worker
        # crash. Without the version it falls back to BLPOP, which can lose the job.
        extra=' +info|server'
    fi
    echo "user $name on #$hash resetchannels ~$prefix* &$prefix* +@all -@admin -@dangerous" \
        "-@scripting -scan -randomkey -dbsize +evalsha +script|load +script|exists$extra" >> users.acl
    {
        echo "REDIS_URL=rediss://$name:$password@<redis-host>:6379/0"
        echo "REDIS_TLS_CA_B64=$(b64 ca.crt)"
        echo "REDIS_TLS_CERT_B64=$(b64 "$name.crt")"
        echo "REDIS_TLS_KEY_B64=$(b64 "$name.key")"
    } > "$name.env"
    write_server_env
    echo "Done. redis.env changed too: update the shared-redis container, then $name."
    ;;
*) die "unknown action: $action" ;;
esac
