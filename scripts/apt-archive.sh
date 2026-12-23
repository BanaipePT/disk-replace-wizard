#!/usr/bin/env bash
# Build the Pages site in a new directory. No files outside the allowlist are served.
set -euo pipefail
export LC_ALL=C
root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root"
deb=disk-replace-wizard_0.8.0-beta_all.deb
tmp=$(mktemp -d)
export GNUPGHOME="$tmp"
cleanup_apt_signing() {
    gpgconf --kill gpg-agent || true
    rm -rf -- "$tmp"
}
trap cleanup_apt_signing EXIT
case "${1:-}" in
    --test)
        gpg --batch --pinentry-mode loopback --passphrase '' --quick-generate-key 'Isolated test archive' rsa3072 sign 0
        ;;
    --publish)
        [[ "$GITHUB_REPOSITORY" == BanaipePT/disk-replace-wizard && "$GITHUB_REF" == refs/tags/v0.8.0-beta ]]
        key=${DRW_APT_SIGNING_KEY:?Missing archive signing identity}
        unset DRW_APT_SIGNING_KEY
        printf '%s\n' "$key" | gpg --batch --import
        unset key
        ;;
    *) exit 2 ;;
esac
fingerprint=$(gpg --batch --with-colons --list-secret-keys | awk -F: '$1=="fpr"{print $10}')
[[ "$fingerprint" =~ ^[0-9A-F]{40}$ ]]
if [[ $1 == --publish ]]; then
    [[ "$fingerprint" == 95F894A1FDBB5F99E57C7C7E193D1E4D39B5B36D ]]
fi
mkdir _site
cp packaging/index.html _site/
mkdir -p _site/apt/{pool/main,dists/beta/main/binary-amd64}
if [[ $1 == --test ]]; then
    gpg --batch --export "$fingerprint" > _site/apt/archive.gpg
    {
        sed -n '1,/^Signed-By:$/p' packaging/disk-replace-wizard.sources
        gpg --batch --armor --export "$fingerprint" | sed -e 's/^$/./' -e 's/^/ /'
    } > _site/apt/disk-replace-wizard.sources
else
    cp packaging/archive.gpg packaging/disk-replace-wizard.sources _site/apt/
fi
bash scripts/previous-apt.sh --check
cp "dist/$deb" previous/disk-replace-wizard_0.{6,7}.0-beta_all.deb _site/apt/pool/main/
cd _site/apt
chmod 644 archive.gpg pool/main/*.deb
index=dists/beta/main/binary-amd64/Packages
apt-ftparchive packages pool/main > "$index"
gzip -n -9 -c "$index" > "$index.gz"
apt-ftparchive -o APT::FTPArchive::Release::Origin=DiskReplaceWizard \
    -o APT::FTPArchive::Release::Label=DiskReplaceWizard \
    -o APT::FTPArchive::Release::Suite=beta -o APT::FTPArchive::Release::Codename=beta \
    -o APT::FTPArchive::Release::Architectures=amd64 \
    -o APT::FTPArchive::Release::Components=main release dists/beta > "$tmp/Release"
mv "$tmp/Release" dists/beta/Release
gpg --batch --local-user "$fingerprint" --digest-algo SHA256 --clearsign --output dists/beta/InRelease dists/beta/Release
gpg --batch --local-user "$fingerprint" --digest-algo SHA256 --armor --detach-sign -o dists/beta/Release.gpg dists/beta/Release
gpgv --keyring "$PWD/archive.gpg" dists/beta/InRelease
gpgv --keyring "$PWD/archive.gpg" dists/beta/Release.gpg dists/beta/Release
chmod 644 dists/beta/{Release,Release.gpg,InRelease}
