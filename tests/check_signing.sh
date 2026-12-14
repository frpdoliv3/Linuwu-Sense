#!/usr/bin/env bash
# Replay the DKMS strip, sign, compress and copy stages without installing.
set -euo pipefail
kernelver=${1:-$(uname -r)}
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp"/{src,module,home/module-signing}
cp Makefile dkms.conf "$tmp"
cp src/linuwu_sense.c "$tmp/src/"
cd "$tmp"
export HOME="$tmp/home"
keys="$HOME/module-signing"
openssl req -new -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=LinuwuTest/ \
    -keyout "$keys/MOK.priv" -outform DER -out "$keys/MOK.der" 2>/dev/null
# Keep even the standalone signing path unprivileged.
printf '#!/bin/sh\nexec "$@"\n' > sudo
chmod +x sudo
export PATH="$tmp:$PATH"
source ./dkms.conf
[[ -z ${POST_BUILD:-} ]]
bash -ec "${MAKE[0]}"
ko="src/linuwu_sense.ko"
[[ -z $(modinfo -F signer "$ko") ]]
strip -g "$ko"
"/lib/modules/$kernelver/build/scripts/sign-file" sha256 "$keys/MOK.priv" "$keys/MOK.der" "$ko"
cp "$ko" module/
zstd -q "$ko"
cp "$ko.zst" module/
for staged in module/*.ko module/*.ko.zst; do
    [[ $(modinfo -F signer "$staged") == LinuwuTest ]]
    echo "Verified $staged"
done
# The standalone target should still sign for the invoking user.
rm "$ko"
make KVER="$kernelver"
[[ $(modinfo -F signer "$ko") == LinuwuTest ]]
