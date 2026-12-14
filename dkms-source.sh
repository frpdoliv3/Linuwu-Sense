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
    check-remove) exit 0 ;;
    add|remove|check) ;;
    *) fail "Expected registered, check, check-remove, add or remove" ;;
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

# DKMS marks installed builds with kernel-<release>-<arch> links. Reading
# these avoids executing old dkms.conf files or installing build-only trees.
modules=/lib/modules
# Keep the release list outside the package directories removed by DKMS.
pending=$database/.linuwu_sense-pending
declare -A installed=()
if [[ $1 != remove ]]; then
    if [[ -e $pending || -L $pending ]]; then
        [[ -f $pending && ! -L $pending ]] || fail "Invalid migration file at $pending"
        while IFS= read -r release || [[ -n $release ]]; do
            [[ $release =~ ^[[:alnum:]][[:alnum:].+_~-]*$ ]] ||
                fail "Invalid kernel release in $pending"
            installed[$release]=1
        done < "$pending"
    fi
    for package in "${registered[@]}"; do
        for active in "$database/${package%/*}"/kernel-*; do
            [[ -L $active ]] || continue
            target=$(readlink -m "$active")
            [[ $target == "$database/$package/"* ]] || continue
            release=${target%/*}
            release=${release##*/}
            arch=${target##*/}
            [[ $release =~ ^[[:alnum:]][[:alnum:].+_~-]*$ &&
               $target == "$database/$package/$release/$arch" &&
               $active == "$database/${package%/*}/kernel-$release-$arch" ]] ||
                fail "Unexpected DKMS installation link at $active"
            installed[$release]=1
        done
    done
    missing=0
    for release in "${!installed[@]}"; do
        if [[ ! -f $modules/$release/build/Makefile ]]; then
            echo "Missing kernel headers for $release. Install matching headers and retry with sudo make install." >&2
            missing=1
        fi
    done
    (( ! missing )) || fail "No DKMS registrations were removed."
fi
[[ $1 != check ]] || exit 0

restore_kernels() {
    local release failed=0
    for release in "${!installed[@]}"; do
        if ! dkms build -m "${current%/*}" -v "$version" -k "$release" ||
           ! dkms install -m "${current%/*}" -v "$version" -k "$release"; then
            echo "Could not restore $release. Retry with sudo dkms install -m ${current%/*} -v $version -k $release" >&2
            failed=1
        fi
    done
    return "$failed"
}

cleanup_stage() {
    local status=$? tmp=$1 dest=$2 staged=$3 link=$database/$current/source
    # A signal can arrive as either rename finishes. Check the directories
    # before discarding the only copy of the previous source.
    if [[ -d $tmp/old && ( -d $tmp/new || ! -d $dest ) ]]; then
        trap '' HUP INT TERM
        # mv -n can succeed without moving anything if the path reappeared.
        if ! mv -nT -- "$tmp/old" "$dest" || [[ -d $tmp/old ]]; then
            fail "Could not restore $dest. Previous source retained at $tmp/old"
        fi
    fi
    # Only undo this attempt's unpublished source. An add can fail after
    # creating the registration, or another directory may now occupy dest.
    if [[ $status != 0 && -n $staged && ! -e $link && ! -L $link &&
          ! -L $dest && $dest -ef /proc/self/fd/$staged ]]; then
        rm -rf -- "$dest"
    fi
    rm -rf -- "$tmp"
}

retire_registered() {
    local package
    for package in "${registered[@]}"; do
        dkms remove -m "${package%/*}" -v "${package#*/}" --all
        if [[ $1 == remove || $package != "$current" ]]; then
            rm -rf -- "$sources/${package/\//-}"
        fi
    done
}

stage_source() (
    local package=$1 dest=$sources/${1/\//-} tmp staged=
    tmp=$(mktemp -d "$sources/.linuwu.XXXXXXXX")
    trap 'cleanup_stage "$tmp" "$dest" "$staged"' EXIT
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
    if [[ ${2:-} == add ]]; then
        # Keep the new directory open across both the rename and registration.
        exec {staged}<"$tmp/new"
    fi
    if [[ -d $dest ]]; then
        [[ -L $database/$package/source ]] || fail "Unregistered source at $dest"
        mv -T -- "$dest" "$tmp/old"
    fi
    mv -T -- "$tmp/new" "$dest"
    if [[ ${2:-} == add ]]; then
        for release in "${!installed[@]}"; do
            echo "Will reinstall $current for $release after DKMS registration."
        done
        # Publish the full set before the first destructive call. On retry
        # merge it with any releases DKMS managed to reinstall.
        if (( ${#installed[@]} )); then
            local record
            record=$(mktemp "$database/.linuwu_sense-pending.XXXXXXXX")
            printf '%s\n' "${!installed[@]}" > "$record"
            mv -T -- "$record" "$pending"
        fi
        retire_registered add
        dkms add -m "${current%/*}" -v "$version"
        restore_kernels
    fi
)

# Replace all registered inputs before DKMS reads even the first one.
for package in "${registered[@]}"; do
    if [[ $1 == remove || $package != "$current" ]]; then
        stage_source "$package"
    fi
done
if [[ $1 == add ]]; then
    stage_source "$current" add
else
    retire_registered remove
fi
# A failed registration or rebuild exits before reaching this point.
rm -f -- "$pending"
