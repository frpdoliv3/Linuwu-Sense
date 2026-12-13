#!/usr/bin/env bash
# Switch the running driver only after DKMS has installed the replacement.
set -euo pipefail

service=linuwu_sense.service
blacklist=/etc/modprobe.d/blacklist-acer_wmi.conf
autoload=/etc/modules-load.d/linuwu_sense.conf
backup=$(mktemp -d)
stopped=false
loaded=false
removed=()
changed=()

finish() {
    local status=$? path module
    if (( status )); then
        set +e
        for path in "${changed[@]}"; do
            if [[ -e $backup/${path##*/} ]]; then
                cp -a --remove-destination "$backup/${path##*/}" "$path" ||
                    echo "Could not restore $path" >&2
            else
                rm -f -- "$path"
            fi
        done
        if $loaded; then rmmod linuwu_sense; fi
        for module in "${removed[@]}"; do
            modprobe "$module" || echo "Could not reload $module" >&2
        done
        if $stopped; then systemctl start "$service"; fi
    fi
    rm -rf -- "$backup"
}
trap finish EXIT
trap 'exit 1' HUP INT TERM

for path in "$blacklist" "$autoload"; do
    if [[ -L $path || ( -e $path && ! -f $path ) ]]; then
        echo "Refusing to overwrite $path" >&2
        exit 1
    fi
    if [[ -f $path ]]; then cp -a -- "$path" "$backup/"; fi
done

if systemctl is-active --quiet "$service"; then
    systemctl stop "$service"
    stopped=true
fi
for module in acer_wmi linuwu_sense; do
    if [[ -d /sys/module/$module ]]; then
        if ! rmmod "$module"; then
            echo "Could not unload $module. Close applications using the driver and retry installation, or reboot and retry." >&2
            exit 1
        fi
        removed+=("$module")
    fi
done
modprobe linuwu_sense
if [[ ! -d /sys/module/linuwu_sense ]]; then
    echo "linuwu_sense did not load" >&2
    exit 1
fi
loaded=true

changed+=("$blacklist")
echo 'blacklist acer_wmi' > "$blacklist"
changed+=("$autoload")
echo linuwu_sense > "$autoload"
