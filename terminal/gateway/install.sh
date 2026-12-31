#!/usr/bin/env bash
# Run on the Linux gateway. Read one organization API key on stdin.
set -euo pipefail
cd "$(dirname "$0")/.."
server=${1:?Expected HTTPS origin, organization UUID and public key path}
tenant=${2:?Missing organization UUID}
pub=${3:?Missing absolute SSH public key path}
port=${TOD_PORT:-2222}
name=tod-gateway-$port
[[ $server =~ ^https://[a-zA-Z0-9.-]+(:[0-9]{1,5})?$ &&
   $tenant =~ ^[[:xdigit:]]{8}(-[[:xdigit:]]{4}){3}-[[:xdigit:]]{12}$ &&
   $port =~ ^[1-9][0-9]{0,4}$ && $port -le 65535 ]] || { echo 'Invalid origin, organization or port' >&2; exit 1; }
[[ $pub = /* && -f $pub ]] && ssh-keygen -lf "$pub" >/dev/null || exit 1
# Accept one bare public key, never authorized_keys options or private keys.
awk 'NR != 1 || $1 !~ /^(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp(256|384|521))$/ {exit 1} END {if(NR!=1) exit 1}' "$pub"
args=()
if [[ -n ${TOD_CA:-} ]]; then
    [[ $TOD_CA = /* && -f $TOD_CA ]] || exit 1
    args+=(-v "$TOD_CA:/etc/ssl/certs/tod.crt:ro" -e SSL_CERT_FILE=/etc/ssl/certs/tod.crt)
fi
actions=
case ${TOD_ALERT_ACTIONS:-0} in
    1) actions=--allow-alert-actions ;;
    0) ;;
    *) exit 1 ;;
esac
if docker container inspect "$name" >/dev/null 2>&1; then
    echo "Container $name already exists. Stop and remove it before reinstalling." >&2
    exit 1
fi
ctx=$(mktemp -d)
trap 'rm -rf "$ctx"' EXIT
cargo build --locked --release --target-dir "${CARGO_TARGET_DIR:-target}" </dev/null
cp "${CARGO_TARGET_DIR:-target}/release/tod" gateway/{Dockerfile,sshd_config} "$ctx/"
echo "ForceCommand /usr/local/bin/tod tui --server $server --tenant $tenant --key-file /state/api $actions" >> "$ctx/sshd_config"
docker build --network="${TOD_BUILD_NETWORK:-default}" -t "$name" "$ctx" </dev/null
docker network inspect "$name" >/dev/null 2>&1 || docker network create "$name" >/dev/null
state=(-v "$name:/state")
if [[ -t 0 ]]; then
    read -rs -p 'Organization API key: ' key
    echo >&2
else
    key=$(cat)
fi
[[ $key =~ ^mktp_[[:alnum:]_-]+$ && ${#key} -le 512 ]] || { echo 'Invalid API key' >&2; exit 1; }
printf '%s' "$key" | docker run --rm -i --network none "${state[@]}" -v "$pub:/operator.pub:ro" --entrypoint sh "$name" -ec '
    umask 077
    test -f /state/host || ssh-keygen -q -t ed25519 -N "" -f /state/host
    install -m 644 /operator.pub /state/authorized_keys
    cat > /state/api.new
    chown tod:tod /state/api.new
    mv /state/api.new /state/api
    /usr/sbin/sshd -t -f /etc/ssh/tod_config
    cat /state/host.pub'
unset key
docker run -d --name "$name" --network "$name" --restart unless-stopped \
    -p "127.0.0.1:$port:2222" -v "$name:/state:ro" "${args[@]}" "$name"
