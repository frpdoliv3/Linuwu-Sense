#!/usr/bin/env bash
# Look up registrations without running DKMS, which sources the installed
# configuration. Earlier installers could leave that file writable by users.
set -euo pipefail

version=$(sed -n 's/^PACKAGE_VERSION="\([0-9.]*\)"$/\1/p' dkms.conf) || exit 2
[[ $version =~ ^[0-9]+(\.[0-9]+)*$ ]] || exit 2
current=linuwu_sense/$version
packages=("$current" linuwu-sense/1.0 linuwu-sense/1.0.0
          linuwu-sense/0.1.0 linuwu-sense/25.701 linuwu_sense/6.13)
sources=/usr/src
database=/var/lib/dkms

# "registered" reserves status 1 for a clean absence.
fail() {
    echo "$*" >&2
    exit 2
}

# Refuse to silently leave another version registered for automatic builds.
for link in "$database"/{linuwu_sense,linuwu-sense}/*/source; do
    [[ -e $link || -L $link ]] || continue
    for package in "${packages[@]}"; do
        [[ $link != "$database/$package/source" ]] || continue 2
    done
    fail "Unsupported DKMS registration at $link"
done

registered=()
for package in "${packages[@]}"; do
    link=$database/$package/source
    dest=$sources/${package/\//-}
    if [[ -L $link ]]; then
        [[ ! -L $dest && $(readlink -m "$link") == "$dest" ]] ||
            fail "Unexpected DKMS source link at $link"
        [[ ! -e $dest || -d $dest ]] || fail "Unexpected source at $dest"
        [[ $(pwd -P) != "$dest" && $(pwd -P) != "$dest/"* ]] ||
            fail "Run the installer from a checkout outside $dest"
        registered+=("$package")
    elif [[ -e $link ]]; then
        fail "Unexpected DKMS source entry at $link"
    fi
done

case ${1:-} in
    registered) (( ${#registered[@]} > 0 )) && exit 0 || exit 1 ;;
    stage|remove|check) ;;
    *) fail "Expected registered, check, stage or remove" ;;
esac

# Check every destination before replacing any of them. Never adopt an
# unregistered source directory, even when it has a familiar name.
for package in "${packages[@]}"; do
    link=$database/$package/source
    dest=$sources/${package/\//-}
    if [[ ! -L $link && $1 != remove && ( -e $dest || -L $dest ) ]]; then
        fail "Unregistered source at $dest. Inspect and move it aside before installing."
    fi
done
[[ $1 != check ]] || exit 0

cleanup_stage() {
    local tmp=$1 dest=$2
    # A signal can arrive as either rename finishes. Check the directories
    # before discarding the only copy of the previous source.
    if [[ -d $tmp/old && ( -d $tmp/new || ! -d $dest ) ]]; then
        trap '' HUP INT TERM
        # mv -n can succeed without moving anything if the path reappeared.
        if ! mv -nT -- "$tmp/old" "$dest" || [[ -d $tmp/old ]]; then
            fail "Could not restore $dest. Previous source retained at $tmp/old"
        fi
    fi
    rm -rf -- "$tmp"
}

stage_source() (
    local package=$1 dest=$sources/${1/\//-} tmp
    tmp=$(mktemp -d "$sources/.linuwu.XXXXXXXX")
    trap 'cleanup_stage "$tmp" "$dest"' EXIT
    trap 'exit 129' HUP
    trap 'exit 130' INT
    trap 'exit 143' TERM
    install -d -o root -g root -m 0755 "$tmp/new" "$tmp/new/src"
    install -o root -g root -m 0644 Makefile "$tmp/new/"
    install -o root -g root -m 0644 src/linuwu_sense.c "$tmp/new/src/"
    install -o root -g root -m 0755 dkms-sign.sh "$tmp/new/"
    # DKMS must see the registered name while retiring a legacy package.
    sed -e "s/^PACKAGE_NAME=.*/PACKAGE_NAME=\"${package%\/*}\"/" \
        -e "s/^PACKAGE_VERSION=.*/PACKAGE_VERSION=\"${package#*\/}\"/" dkms.conf > "$tmp/config"
    install -o root -g root -m 0644 "$tmp/config" "$tmp/new/dkms.conf"
    if [[ -d $dest ]]; then
        mv -T -- "$dest" "$tmp/old"
    fi
    mv -T -- "$tmp/new" "$dest"
)

# Replace all registered inputs before DKMS reads even the first one.
for package in "${registered[@]}"; do
    stage_source "$package"
done
if [[ $1 == stage && ! -L $database/$current/source ]]; then
    stage_source "$current"
fi
for package in "${registered[@]}"; do
    dkms remove -m "${package%/*}" -v "${package#*/}" --all
    if [[ $1 == remove || $package != "$current" ]]; then
        rm -rf -- "$sources/${package/\//-}"
    fi
done
