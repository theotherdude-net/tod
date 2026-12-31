#!/bin/sh
# Offline TOD Agent installer. The packager adds a checked archive after "exit".
set -eu
umask 077
PATH=/usr/sbin:/usr/bin:/sbin:/bin
export PATH
die() { printf '%s\n' "$*" >&2; exit 1; }
help() {
    cat <<'USAGE'
TOD Agent V10 · Linux with systemd
  sudo sh <installer> [agent.json]   Install or resume setup
  sudo sh <installer> --update      Replace the program and keep this pairing
  sudo sh <installer> --remove      Remove the service and retain private data
  sh <installer> --verify            Check the embedded archive
  sh <installer> --license           Read the license
USAGE
}
[ "$#" -le 1 ] || { help; exit 2; }
case "${1-}" in
    --help|-h) help; exit 0;;
    --update|--remove|--verify|--license) mode=$1;;
    -*) help; exit 2;;
    *) mode=install;;
esac
work=$(mktemp -d /tmp/tod-installer.XXXXXXXX)
trap 'rm -rf -- "$work"' EXIT
trap 'exit 1' HUP INT TERM
tail -n +@START@ -- "$0" > "$work/data"
actual=$(sha256sum "$work/data")
[ "${actual%% *}" = '@SHA256@' ] || die "Installer checksum failed. Get a fresh copy."
if [ "$mode" = --verify ]; then echo 'Verified TOD Agent · @CPU@'; exit 0; fi
tar -xzf "$work/data" -C "$work"
if [ "$mode" = --license ]; then cat "$work/LICENSE"; exit 0; fi
[ "$(uname -s)" = Linux ] && [ "$(uname -m)" = @CPU@ ] || die 'Choose the installer for this Linux CPU.'
[ "$(id -u)" = 0 ] || die 'Run the installer with sudo.'
[ -d /run/systemd/system ] || die 'This installer requires a running systemd host.'
for tool in cmp install runuser getent useradd systemctl stat nologin; do
    command -v "$tool" >/dev/null || die "Missing system tool: $tool"
done
unit=tod-agent.service
service=/etc/systemd/system/$unit
dir=/usr/local/lib/tod-agent
exe=$dir/tod-agent
etc=/etc/tod-agent
config=$etc/agent.json
marker=$etc/.managed-v10
state=/var/lib/tod-agent
confirm() {
    printf '%s [y/N] ' "$1"
    IFS= read -r answer || exit 1
    case "$answer" in y|Y|yes|YES) ;; *) echo 'Cancelled.'; exit 0;; esac
}
for path in "$dir" "$etc" "$state" "$config" "$service" "$marker" "$exe"; do
    [ ! -L "$path" ] || die "Review the link at $path before setup."
done
owned=no
if [ -f "$marker" ]; then
    [ "$(stat -c '%u:%g:%a' "$marker")" = 0:0:600 ] || die 'Review the installer record.'
    [ "$(stat -c '%u:%a' "$etc")" = 0:750 ] || die 'Review configuration folder permissions.'
    id=$(cat "$marker")
    printf '%s\n' "$id" | grep -Eq '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$' || die 'Review the enrollment ID.'
    [ -f "$config" ] && [ "$(stat -c '%u:%G:%a' "$config")" = 0:tod-agent:640 ] || die 'Review the configuration file.'
    [ "$(stat -c '%U:%G:%a' "$state")" = tod-agent:tod-agent:700 ] || die 'Review the private state folder.'
    [ "$(id -u tod-agent)" != 0 ] || die 'Use a non-root service account.'
    if [ -e "$dir" ]; then
        [ "$(stat -c '%u:%g:%a' "$dir")" = 0:0:755 ] || die 'Review the program folder.'
    fi
    if [ -e "$service" ]; then
        [ -f "$dir/tod-agent.service" ] && cmp -s "$dir/tod-agent.service" "$service" || die 'The service unit changed. Review it before continuing.'
    fi
    owned=yes
else
    [ "$mode" = install ] || die 'No installer-managed agent was found.'
    for path in "$dir" "$etc" "$state" "$service"; do
        [ ! -e "$path" ] || die "Existing installation at $path. Keep it and use the manual upgrade guide."
    done
    if getent passwd tod-agent >/dev/null || getent group tod-agent >/dev/null ||
       systemctl cat "$unit" >/dev/null 2>&1; then
        die 'An account or unit already exists. Review the manual upgrade guide.'
    fi
fi
if [ "$mode" = --remove ]; then
    confirm "Stop and remove TOD Agent? Keep $etc, $state and their account?"
    if [ -f "$service" ]; then
        systemctl disable --now "$unit"
        rm -f "$service"
        systemctl daemon-reload
    fi
    rm -f "$exe" "$dir/tod-agent.service" "$dir/LICENSE" "$dir/THIRD-PARTY.txt"
    rmdir "$dir" 2>/dev/null || true
    echo "Service removed. To retire this host, revoke its enrollment in TOD. Private files remain in $etc and $state."
    exit 0
fi
if [ "$owned" = no ] || { [ "$mode" = install ] && [ "$#" = 1 ]; }; then
    if [ "$owned" = yes ]; then
        if systemctl is-active --quiet "$unit" || [ -e "$state/$id.token" ] || [ -L "$state/$id.token" ]; then
            die 'This service already has a pairing. Use --update to keep it.'
        fi
        "$work/tod-agent" "$config" --check-setup >/dev/null || die 'Review the existing host file before trying again.'
    fi
    file=${1-}
    if [ -z "$file" ]; then
        echo 'In Connected services, enroll a remote poller for Linux and download agent.json.'
        printf 'Path to the file [agent.json] '
        IFS= read -r file || exit 1
        [ -n "$file" ] || file=agent.json
    fi
    [ -f "$file" ] && [ ! -L "$file" ] || die 'Choose a regular agent.json file.'
    head -c 8193 -- "$file" > "$work/agent.json"
    preview=$("$work/tod-agent" "$work/agent.json" --check-setup) || die 'No settings were installed.'
    id=$(printf '%s\n' "$preview" | tail -1)
    printf 'TOD server   %s\nEnrollment   %s\n' "$(printf '%s\n' "$preview" | head -1)" "$id"
    if [ "$owned" = no ]; then
        confirm 'Create the tod-agent account and install the service on this host?'
        useradd --system --user-group --no-create-home --home-dir "$state" --shell "$(command -v nologin)" tod-agent
        install -d -o tod-agent -g tod-agent -m 0700 "$state"
        install -d -o root -g tod-agent -m 0750 "$etc"
    else
        [ ! -e "$state/$id.token" ] && [ ! -L "$state/$id.token" ] || die 'Choose an unused enrollment.'
        confirm 'Replace the unpaired enrollment with this one?'
    fi
    install -o root -g tod-agent -m 0640 "$work/agent.json" "$etc/.next"
    mv -fT "$etc/.next" "$config"
    printf '%s\n' "$id" > "$marker"
else
    if [ "$mode" = install ] && systemctl is-active --quiet "$unit"; then
        echo 'TOD Agent is running. Use --update to replace the program.'
        exit 0
    fi
    confirm "Install this program for enrollment $id and keep existing settings?"
fi
active=no
if systemctl is-active --quiet "$unit"; then active=yes; fi
if [ "$mode" = --update ]; then
    [ -f "$exe" ] && [ -f "$service" ] || die 'Run setup without arguments to resume first.'
    cp -p "$exe" "$work/old"
    cp -p "$service" "$work/old-unit"
    if [ "$active" = yes ]; then systemctl stop "$unit"; fi
fi
install_files() {
    install -d -o root -g root -m 0755 "$dir" &&
    install -o root -g root -m 0755 "$1" "$dir/.new" &&
    mv -fT "$dir/.new" "$exe" &&
    install -o root -g root -m 0644 "$2" "$dir/tod-agent.service" &&
    install -o root -g root -m 0644 "$2" "$service" &&
    systemctl daemon-reload
}
install -d -o root -g root -m 0755 "$dir"
install -m 0644 "$work/LICENSE" "$work/THIRD-PARTY.txt" "$dir/"
if [ "$mode" = --update ]; then
    if install_files "$work/tod-agent" "$work/tod-agent.service" &&
       { [ "$active" = no ] || { systemctl start "$unit" && systemctl is-active --quiet "$unit"; }; }; then
        echo 'Program updated. Pairing and prior service state retained.'
        exit 0
    fi
    install_files "$work/old" "$work/old-unit" || die 'Restore failed. Inspect the installed unit and program.'
    if [ "$active" = yes ]; then systemctl start "$unit"; fi
    die 'Update failed. The earlier program and unit were restored.'
fi
install_files "$work/tod-agent" "$work/tod-agent.service" || die 'Setup incomplete. Run the installer again.'
if [ ! -e "$state/$id.token" ]; then
    review=$("$exe" "$config" --check-setup)
    [ "$(printf '%s\n' "$review" | tail -1)" = "$id" ] || die 'The enrollment changed. Review the host file.'
    printf 'Pair with %s\n' "$(printf '%s\n' "$review" | head -1)"
    runuser -u tod-agent -- "$exe" "$config" --pair || die 'Check this enrollment in TOD. For an expired code, enroll again and run setup with the new file. Otherwise resume without a file.'
fi
runuser -u tod-agent -- "$exe" "$config" --once || die 'Check HTTPS and Remote pollers. Rerun this installer without a file to retry.'
systemctl enable --now "$unit"
systemctl is-active --quiet "$unit" || die 'Check systemctl status tod-agent.service.'
echo 'Connected. TOD Agent starts at boot. Check last contact under Connected services → Remote pollers.'
exit 0
# TOD ARCHIVE
