#!/usr/bin/env bash
# Look up registrations without running DKMS, which sources the installed
# configuration. Earlier installers could leave that file writable by users.
set -euo pipefail

version=$(sed -n 's/^PACKAGE_VERSION="\([0-9.]*\)"$/\1/p' dkms.conf)
[[ $version =~ ^[0-9]+(\.[0-9]+)*$ ]] || exit 1
current=linuwu_sense/$version
packages=("$current" linuwu-sense/1.0 linuwu-sense/1.0.0)
sources=/usr/src
database=/var/lib/dkms

fail() {
    echo "$*" >&2
    exit 1
}

registered=()
for package in "${packages[@]}"; do
    link=$database/$package/source
    if [[ -L $link ]]; then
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
    if [[ -L $link ]]; then
        [[ ! -L $dest && $(readlink -m "$link") == "$dest" ]] ||
            fail "Unexpected DKMS source link at $link"
        [[ ! -e $dest || -d $dest ]] || fail "Unexpected source at $dest"
        [[ $(pwd -P) != "$dest" && $(pwd -P) != "$dest/"* ]] ||
            fail "Run the installer from a checkout outside $dest"
    elif [[ $1 != remove && ( -e $dest || -L $dest ) ]]; then
        fail "Unregistered source at $dest. Inspect and move it aside before installing."
    fi
done
[[ $1 != check ]] || exit 0

stage_source() (
    local package=$1 dest=$sources/${1/\//-} tmp
    tmp=$(mktemp -d "$sources/.linuwu.XXXXXXXX")
    trap 'rm -rf -- "$tmp"' EXIT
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
    if ! mv -T -- "$tmp/new" "$dest"; then
        trap - EXIT
        [[ ! -d $tmp/old ]] || mv -T -- "$tmp/old" "$dest"
        fail "Source replacement failed. Check $tmp"
    fi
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
