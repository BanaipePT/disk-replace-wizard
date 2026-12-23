#!/usr/bin/env bash
# Build and inspect only. Never run maintainer scripts on the build host.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p dist
file=disk-replace-wizard_1.1.0-beta_all.deb
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
export SOURCE_DATE_EPOCH=1782864000
python3 build.py "$tmp/$file"
test "$(dpkg-deb -f "$tmp/$file" Package)" = disk-replace-wizard
test "$(dpkg-deb -f "$tmp/$file" Version)" = '1.1.0~beta'
dpkg --compare-versions '1.1.0~beta' gt '1.0.0~beta'
dpkg --compare-versions '1.1.0~beta' lt '1.1.0'
dpkg-deb --raw-extract "$tmp/$file" "$tmp/root"
(
    cd "$tmp/root"
    md5sum -c DEBIAN/md5sums
    for script in DEBIAN/{prerm,postinst,postrm} usr/sbin/* usr/lib/disk-replace-wizard/apt-maint; do sh -n "$script"; done
    test -x usr/sbin/disk-replace-wizard-plugin
    test -f usr/lib/disk-replace-wizard/drw_ledger.py
    test -f usr/lib/systemd/system/disk-replace-wizard-render.service
    test -f usr/lib/disk-replace-wizard/DiskReplaceWizard.pm
    test -f usr/share/doc/disk-replace-wizard/LICENSE
    test -z "$(find . \( -name pvemanagerlib.js -o -name Nodes.pm -o -name '*.pyc' \) -print)"
    python3 -I usr/lib/disk-replace-wizard/install.py --help >/dev/null
    python3 -I usr/lib/disk-replace-wizard/replacement.py --help >/dev/null
)
cp "$tmp/$file" dist/
(cd dist && sha256sum "$file" > SHA256SUMS && sha256sum -c SHA256SUMS)
if grep -Fq 'OWNER/disk-replace-wizard' "$tmp/root/usr/share/doc/disk-replace-wizard/README.md"; then
    echo "Missing repository substitution" >&2
    exit 1
fi
