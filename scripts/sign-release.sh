#!/usr/bin/env bash
# One release per key. A temporary runner never receives a reusable signing secret.
set -euo pipefail
export LC_ALL=C
umask 077
scripts=$(cd "$(dirname "$0")" && pwd)
cd "${1:?Supply the directory containing the unsigned build}"
deb=disk-replace-wizard_0.7.0-beta_all.deb
test ! -e release-key.asc
[[ $(ar t "$deb") == $'debian-binary\ncontrol.tar.xz\ndata.tar.xz' ]]
[[ $(dpkg-deb -f "$deb" Version) == '0.7.0~beta' ]]
printf '%s  %s\n' "$(sha256sum "$deb" | cut -d' ' -f1)" "$deb" | cmp - SHA256SUMS
tmp=$(mktemp -d)
export GNUPGHOME="$tmp"
cleanup_signing_home() {
    gpgconf --kill gpg-agent || true
    rm -rf -- "$tmp"
}
trap cleanup_signing_home EXIT
gpg --no-options --batch --pinentry-mode loopback --passphrase '' --quick-generate-key \
    'Disk Replace Wizard v0.7.0-beta (single release)' rsa3072 sign 0
fingerprint=$(gpg --batch --with-colons --list-secret-keys | awk -F: '$1=="fpr"{print $10}')
[[ "$fingerprint" =~ ^[0-9A-F]{40}$ ]]
gpg --batch --armor --export "$fingerprint" > release-key.asc
sign=(gpg --no-options --batch --local-user "$fingerprint" --digest-algo SHA256 --detach-sign)
ar p "$deb" debian-binary control.tar.xz data.tar.xz > "$tmp/payload"
"${sign[@]}" --output "$tmp/_gpgorigin" "$tmp/payload"
ar rD "$deb" "$tmp/_gpgorigin"
sha256sum "$deb" > SHA256SUMS
for file in "$deb" SHA256SUMS; do
    "${sign[@]}" --armor --output "$file.asc" "$file"
done
bash "$scripts/verify-release.sh" "$fingerprint"
if command -v debsig-verify >/dev/null; then
    id=${fingerprint: -16}
    mkdir -p "$tmp/policies/$id" "$tmp/keyrings/$id"
    gpg --batch --export "$fingerprint" > "$tmp/keyrings/$id/key.gpg"
    cat > "$tmp/policies/$id/origin.pol" <<XML
<?xml version="1.0"?>
<!DOCTYPE Policy SYSTEM "https://www.debian.org/debsig/1.0/policy.dtd">
<Policy xmlns="https://www.debian.org/debsig/1.0/">
  <Origin Name="Disk Replace Wizard" id="$id" Description="Release signing key"/>
  <Selection><Required Type="origin" File="key.gpg" id="$id"/></Selection>
  <Verification><Required Type="origin" File="key.gpg" id="$id"/></Verification>
</Policy>
XML
    debsig-verify --policies-dir "$tmp/policies" --keyrings-dir "$tmp/keyrings" "$deb"
fi
mkdir "$tmp/negative"
cp "$deb" "$deb.asc" SHA256SUMS SHA256SUMS.asc release-key.asc "$tmp/negative/"
(
    cd "$tmp/negative"
    reject_changed() {
        if bash "$scripts/verify-release.sh" "$1" >/dev/null 2>&1; then
            echo 'Unexpected signature acceptance' >&2
            exit 1
        fi
    }
    reject_changed 0000000000000000000000000000000000000000
    printf x >> "$deb"
    reject_changed "$fingerprint"
    truncate -s -1 "$deb"
    printf x >> SHA256SUMS
    reject_changed "$fingerprint"
    echo 'Rejected wrong key, changed package and changed manifest'
)
echo "Release fingerprint $fingerprint"
