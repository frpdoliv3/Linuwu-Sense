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
    add|install|remove|check) ;;
    *) fail "Expected registered, check, check-remove, add, install or remove" ;;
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
running=
if [[ $1 == install ]]; then
    running=$(uname -r)
    [[ -f $modules/$running/build/Makefile ]] || fail "Missing kernel headers for $running"
fi
# Keep the release list outside the package directories removed by DKMS.
pending=$database/.linuwu_sense-pending
declare -A installed=()
declare -A active_releases=()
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
            active_releases[$active]=$package/$release/$arch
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

# Preserve the actual, possibly signed/compressed modules before remove --all.
# The pending list also includes releases from earlier attempts which may no
# longer have an installed build. Only snapshot releases with an active link.
snapshot_kernels() {
    local active release name target archive saved
    for active in "${!active_releases[@]}"; do
        target=${active_releases[$active]}
        release=${target%/*}
        release=${release##*/}
        name=${active%/*}
        name=${name##*/}
        archive=$name/original_module/$release
        saved=$tmp/saved/$release
        if [[ ! -d $saved ]]; then
            mkdir -p "$saved/db" "$saved/files"
            (cd "$modules/$release"
             find . \( -path ./build -o -path ./source \) -prune -o \
                 \( -type f -o -type l \) \
                 \( -name linuwu_sense.ko -o -name 'linuwu_sense.ko.*' \) \
                 -exec cp -a --parents -t "$saved/files" -- {} +)
        fi
        (cd "$database"
         cp -a --parents -t "$saved/db" -- "$target" "${target%/*/*}/source" \
             "$name/${active##*/}"
         if [[ -d $archive ]]; then cp -a --parents "$archive" "$saved/db"; fi)
    done
}

recover_kernels() {
    local release saved link failed=0 link_error
    local -a files
    shopt -s nullglob
    for release in "${!installed[@]}"; do
        saved=$tmp/saved/$release
        [[ -d $saved ]] || continue
        link_error=0
        # A successfully installed replacement may have a different path
        # or compression. Let DKMS withdraw it before restoring the snapshot.
        if [[ $release == "$running" ]] && $running_installed; then
            dkms uninstall -m "${current%/*}" -v "$version" -k "$release" || link_error=1
        fi
        # install can fail after publishing the new active link. A legacy
        # registration may use a different name from the replacement.
        for link in "$database/${current%/*}"/kernel-"$release"-*; do
            if [[ -L $link && $(readlink -m "$link") == "$database/$current/$release/"* ]]; then
                unlink "$link" || link_error=1
            fi
        done
        files=("$saved/files/"*)
        if cp -a --remove-destination "$saved/db/"* "$database/" &&
           { (( ! ${#files[@]} )) || cp -a --remove-destination "${files[@]}" "$modules/$release/"; } &&
           depmod -a "$release" && (( ! link_error )); then
            echo "Restored previous installation for $release. Retry with sudo make install." >&2
        else
            echo "Recovery failed for $release. Backup retained at $saved" >&2
            failed=1
        fi
    done
    return "$failed"
}

restore_kernels() {
    local release failed=0
    for release in "${!installed[@]}"; do
        if ! dkms build -m "${current%/*}" -v "$version" -k "$release" ||
           ! dkms install -m "${current%/*}" -v "$version" -k "$release"; then
            echo "Could not upgrade $release. Retry with sudo make install." >&2
            failed=1
        elif [[ $release == "$running" ]]; then
            # Keep the running build recoverable until activation commits.
            running_installed=true
        else
            # Keep successful upgrades when another kernel fails.
            unset 'installed[$release]'
        fi
    done
    return "$failed"
}

cleanup_stage() {
    local status=$? tmp=$1 dest=$2 staged=$3 link=$database/$current/source
    local disk_failed=0
    if $migrating; then
        trap '' HUP INT TERM
        if (( status )); then
            recover_kernels || disk_failed=1
        fi
        # Reload only after the previous build is back on disk and indexed.
        if [[ -n $backup ]]; then finish_activation "$status" "$disk_failed"; fi
        if (( disk_failed )); then exit 2; fi
        # A recovered registration still needs its sanitized source.
        local retired
        for retired in "${registered[@]}"; do
            if [[ $retired != "$current" && ! -L $database/$retired/source ]]; then
                rm -rf -- "$sources/${retired/\//-}"
            fi
        done
    fi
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
        if [[ $1 == remove ]]; then
            rm -rf -- "$sources/${package/\//-}"
        fi
    done
}

stage_source() (
    local package=$1 dest=$sources/${1/\//-} tmp staged= migrating=false
    local running_installed=false backup=
    tmp=$(mktemp -d "$sources/.linuwu.XXXXXXXX")
    trap 'cleanup_stage "$tmp" "$dest" "$staged"' EXIT
    trap 'exit 129' HUP
    trap 'exit 130' INT
    trap 'exit 143' TERM
    install -d -o root -g root -m 0755 "$tmp/new" "$tmp/new/src"
    install -o root -g root -m 0644 Makefile "$tmp/new/"
    install -o root -g root -m 0644 src/linuwu_sense.c "$tmp/new/src/"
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
        snapshot_kernels
        migrating=true
        retire_registered add
        dkms add -m "${current%/*}" -v "$version"
        # A full install also needs the running kernel, exactly once. Keep
        # fresh installs out of the list of previously installed releases.
        if [[ -n $running ]]; then installed[$running]=1; fi
        restore_kernels
        if [[ -n $running ]]; then
            # Share this subshell's EXIT trap across installation and binding.
            source ./activate-driver.sh install
        fi
    fi
)

# Replace all registered inputs before DKMS reads even the first one.
for package in "${registered[@]}"; do
    if [[ $1 == remove || $package != "$current" ]]; then
        stage_source "$package"
    fi
done
if [[ $1 == add || $1 == install ]]; then
    stage_source "$current" add
else
    retire_registered remove
fi
# A failed registration or rebuild exits before reaching this point.
rm -f -- "$pending"
