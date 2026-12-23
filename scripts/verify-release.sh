#!/usr/bin/env bash
# Run a trusted copy with a fingerprint obtained through a separate channel.
set -euo pipefail
export LC_ALL=C
expected=${1:?Supply the independently verified OpenPGP fingerprint}
[[ "$expected" =~ ^[0-9A-F]{40}$ ]] || exit 1
deb=disk-replace-wizard_1.1.0-beta_all.deb
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
export GNUPGHOME="$tmp"
gpg --no-options --batch --dearmor -o "$tmp/release.gpg" release-key.asc
verify=(gpg --no-options --batch --no-autostart --no-default-keyring --keyring "$tmp/release.gpg")
actual=$("${verify[@]}" --with-colons --list-keys | awk -F: '$1=="fpr"{print $10}')
[[ "$actual" == "$expected" ]] || { echo 'Wrong signing key' >&2; exit 1; }
verify_signature() {
    "${verify[@]}" --no-auto-key-retrieve --status-fd 1 --verify "$1" "$2" > "$tmp/result"
    grep -Fq "[GNUPG:] VALIDSIG $expected " "$tmp/result"
}
verify_signature SHA256SUMS.asc SHA256SUMS
verify_signature "$deb.asc" "$deb"
printf '%s  %s\n' "$(sha256sum "$deb" | cut -d' ' -f1)" "$deb" | cmp - SHA256SUMS
[[ $(ar t "$deb") == $'debian-binary\ncontrol.tar.xz\ndata.tar.xz\n_gpgorigin' ]]
ar p "$deb" debian-binary control.tar.xz data.tar.xz > "$tmp/payload"
ar p "$deb" _gpgorigin > "$tmp/origin"
verify_signature "$tmp/origin" "$tmp/payload"
[[ $(dpkg-deb -f "$deb" Package) == disk-replace-wizard ]]
[[ $(dpkg-deb -f "$deb" Version) == '1.1.0~beta' ]]
echo "Verified $deb ($actual)"
