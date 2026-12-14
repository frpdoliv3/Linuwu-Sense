#!/usr/bin/env bash
# Switch the running driver only after DKMS has installed the replacement.
# Also used by all uninstallers before deleting any files or registrations.
set -euo pipefail

action=${1:-install}
[[ $action == install || $action == remove ]] || exit 2
service=linuwu_sense.service
unit=/etc/systemd/system/$service
helper=/usr/local/lib/linuwu-sense/state.py
blacklist=/etc/modprobe.d/blacklist-acer_wmi.conf
autoload=/etc/modules-load.d/linuwu_sense.conf
device=/sys/module/linuwu_sense/drivers/platform:acer-wmi/acer-wmi

fail() {
    echo "$*" >&2
    exit 1
}

# A successful stop job can still leave the unit failed after ExecStop.
# Do not replay old settings over an unsaved session, even on a retry.
check_service() {
    if systemctl is-failed --quiet "$service"; then
        echo "State service failed. Check journalctl -u $service before retrying." >&2
        return 1
    else
        [[ $? == 1 ]]
    fi
}

stop_service() {
    systemctl stop "$service" && check_service
}

wait_for_device() {
    local attempt
    for ((attempt=0; attempt<20; attempt++)); do
        [[ ! -d $device ]] || return 0
        sleep 0.1
    done
    [[ -d $device ]]
}

was_active=false
was_enabled=false
had_stock=false
had_driver=false
[[ ! -d /sys/module/acer_wmi ]] || had_stock=true
[[ ! -d /sys/module/linuwu_sense ]] || had_driver=true
state=$(systemctl show --property=LoadState --value "$service")
case "$state" in
    not-found) ;;
    loaded)
        check_service || exit 1
        if systemctl is-active --quiet "$service"; then was_active=true; fi
        if systemctl is-enabled --quiet "$service"; then was_enabled=true; fi ;;
    *) fail "Cannot safely manage $service (LoadState=$state)" ;;
esac

changed=()
switching=false
loaded=false
service_changed=false
enable_changed=false
started=false

rollback() {
    local path disk_failed=$1 failed=$1 safe=true
    if $started && ! stop_service; then
        echo "Could not safely stop the replacement service." >&2
        safe=false
        failed=1
    fi
    if $enable_changed && ! $was_enabled; then
        systemctl disable "$service" || failed=1
    fi
    for path in "${changed[@]}"; do
        if [[ -f $backup/${path##*/} ]]; then
            cp -a --remove-destination "$backup/${path##*/}" "$path" || failed=1
        else
            rm -f -- "$path" || failed=1
        fi
    done
    if $service_changed; then systemctl daemon-reload || failed=1; fi
    if $enable_changed && $was_enabled; then systemctl enable "$service" || failed=1; fi

    # Older units unload the driver in ExecStop. Use the pre-stop snapshot
    # even if this script never had to issue the corresponding rmmod.
    if $safe && $loaded && [[ -d /sys/module/linuwu_sense ]]; then
        rmmod linuwu_sense || failed=1
    fi
    if ! $had_stock && [[ -d /sys/module/acer_wmi ]]; then
        rmmod acer_wmi || failed=1
    fi
    if $had_driver && [[ ! -d /sys/module/linuwu_sense ]]; then
        if (( disk_failed )) || ! modprobe linuwu_sense || ! wait_for_device; then
            echo "Could not restore a bound linuwu_sense driver." >&2
            failed=1
            if [[ -d /sys/module/linuwu_sense ]]; then rmmod linuwu_sense; fi
            had_stock=true
        fi
    fi
    if $had_stock && [[ ! -d /sys/module/acer_wmi ]]; then
        modprobe acer_wmi || failed=1
    fi
    if $was_active && (( ! failed )); then
        systemctl start "$service" && systemctl is-active --quiet "$service" || failed=1
    fi
    return "$failed"
}

finish_activation() {
    local status=$1 disk_failed=$2
    trap '' HUP INT TERM
    if (( status )) && $switching; then
        if ! rollback "$disk_failed"; then
            echo "Driver recovery incomplete. Check the service and modules before rebooting. Backup retained at $backup" >&2
            return 0
        fi
    fi
    rm -rf -- "$backup"
}
backup=$(mktemp -d)
if [[ ${BASH_SOURCE[0]} == "$0" ]]; then
    trap 'finish_activation "$?" 0' EXIT
    trap 'exit 1' HUP INT TERM
fi

if [[ $action == install ]]; then
    for path in "$blacklist" "$autoload" "$unit" "$helper"; do
        if [[ -L $path || ( -e $path && ! -f $path ) ]]; then
            fail "Refusing to overwrite $path"
        fi
        if [[ -f $path ]]; then cp -a -- "$path" "$backup/"; fi
    done
fi

if [[ $state == loaded ]]; then
    stop_service || fail "Could not safely stop $service. Keeping the current driver."
fi
switching=true

unload() {
    if [[ -d /sys/module/$1 ]]; then
        rmmod "$1" || fail "Could not unload $1. Close applications using the driver and retry."
    fi
}

if [[ $action == remove ]]; then
    unload linuwu_sense
    if ! $had_stock && { $had_driver || [[ -f $blacklist ]]; }; then
        modprobe acer_wmi || fail "Could not load acer_wmi."
    fi
    if [[ $state == loaded ]]; then
        enable_changed=true
        systemctl disable "$service" || fail "Could not disable $service."
    fi
    exit 0
fi

unload acer_wmi
unload linuwu_sense
modprobe linuwu_sense || fail "Could not load linuwu_sense."
loaded=true
wait_for_device || fail "linuwu_sense did not bind to the acer-wmi device."

changed+=("$unit" "$helper")
service_changed=true
make install-state || fail "Failed to install state service files."
systemctl daemon-reload || fail "systemctl daemon-reload failed."
if ! $was_enabled; then
    enable_changed=true
    systemctl enable "$service" || fail "systemctl enable $service failed."
fi
systemctl start "$service" || fail "systemctl start $service failed."
started=true
systemctl is-active --quiet "$service" || fail "$service is not active."

changed+=("$blacklist")
echo 'blacklist acer_wmi' > "$blacklist" || fail "Failed to write $blacklist."
changed+=("$autoload")
echo linuwu_sense > "$autoload" || fail "Failed to write $autoload."
