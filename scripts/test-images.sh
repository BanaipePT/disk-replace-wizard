#!/usr/bin/env bash
# Unprivileged test. Only use regular files in a private temporary directory.
set -euo pipefail
cd "$(dirname "$0")/.."
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
truncate -s 256M "$tmp/source.img" "$tmp/target.img"
sgdisk -n 1:2048:+1M -t 1:ef02 -n 2:0:+64M -t 2:ef00 -n 3:0:0 -t 3:bf01 "$tmp/source.img"
sgdisk --backup="$tmp/template.gpt" "$tmp/source.img"
sgdisk --load-backup="$tmp/template.gpt" --randomize-guids "$tmp/target.img"
for idx in 1 2 3; do
    get_id() { LC_ALL=C sgdisk -i "$idx" "$1" | awk '/Partition unique GUID:/ {print $4}'; }
    original=$(get_id "$tmp/source.img")
    fresh=$(get_id "$tmp/target.img")
    test -n "$fresh" && test -n "$original" && test "$original" != "$fresh" || exit 1
done
truncate -s 128M "$tmp/esp.img"
mkfs.fat -F 32 "$tmp/esp.img"
mmd -i "$tmp/esp.img" ::/EFI ::/EFI/BOOT ::/EFI/proxmox ::/grub ::/loader ::/loader/entries
echo 'Test fixture' > "$tmp/file"
for name in EFI/BOOT/BOOTX64.EFI EFI/proxmox/vmlinuz-test EFI/proxmox/initrd.img-test grub/grub.cfg loader/entries/test.conf; do
    mcopy -i "$tmp/esp.img" "$tmp/file" "::/$name"
done
python3 -B - "$tmp" <<'PY'
from pathlib import Path
import sys
import replacement as backend
base=Path(sys.argv[1])
print(backend.verify_gpt(str(base/'target.img')))
esp=str(base/'esp.img')
backend.run('fsck.fat','-n',esp)
print(backend.run('mdir','-i',esp,'-b','-s','::/'))
for mode,loader in [('UEFI','systemd-boot'),('UEFI','GRUB'),('BIOS','GRUB')]:
    backend.verify_files(esp,dict(boot=dict(mode=mode,loader=loader)))
print('Regular-file GPT and FAT checks passed. No boot or block device test.')
PY
