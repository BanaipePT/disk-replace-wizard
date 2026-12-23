#!/bin/bash
# Disposable GitHub VM only. Never boot or attach a host disk.
set -euo pipefail
[[ ${GITHUB_ACTIONS:-} == true && ${RUNNER_ENVIRONMENT:-} == github-hosted ]]
sudo apt-get update -qq
sudo apt-get install -y --no-install-recommends qemu-system-x86 seabios ovmf grub-pc-bin grub2-common mtools dosfstools gdisk cpio sbsigntool
export PYTHONPATH="$PWD"
dir=$(mktemp -d)
cd "$dir"
loop=
cleanup() {
    if mountpoint -q "$dir/esp"; then sudo umount "$dir/esp"; fi
    if [[ -n $loop ]]; then sudo losetup -d "$loop"; fi
    rm -rf "$dir"
}
trap cleanup EXIT
kernel=$(apt-cache depends linux-image-virtual | awk '/Depends: linux-image-[0-9].*-generic$/{print $2; exit}')
test -n "$kernel"
apt-get download "$kernel" grub-efi-amd64-signed shim-signed systemd-boot-efi busybox-static
for package in *.deb; do dpkg-deb -x "$package" bundle; done
cp bundle/boot/vmlinuz-* vmlinuz
mkdir -p root/{dev,proc,sys} esp
cp "$(find bundle -name busybox -type f | head -1)" root/busybox
cat > root/init <<'INIT'
#!/busybox sh
/busybox mount -t devtmpfs devtmpfs /dev
exec >/dev/ttyS0 2>&1
/busybox mount -t sysfs sysfs /sys
/busybox mount -t proc proc /proc
mode=BIOS
if [ -d /sys/firmware/efi ]; then
    mode=EFI
    /busybox mount -t efivarfs efivarfs /sys/firmware/efi/efivars
    /busybox dmesg | /busybox grep -i 'secure boot'
    if /busybox dmesg | /busybox grep -qiE 'secureboot: Secure boot enabled|efi: Secure boot enabled'; then
        mode=SECURE
    fi
fi
echo "DRW-LINUX-OK-$mode"
/busybox poweroff -f
INIT
chmod +x root/init
(cd root && find . | cpio -o -H newc | gzip >../initrd)
truncate -s 256M boot.img
sgdisk -n 1:2048:+1M -t 1:ef02 -n 2:0:0 -t 2:ef00 boot.img
loop=$(sudo losetup --find --show --partscan "$dir/boot.img")
[[ $loop =~ ^/dev/loop[0-9]+$ ]]
sudo udevadm settle
sudo mkfs.vfat -F 32 "${loop}p2"
sudo mount "${loop}p2" esp
sudo grub-install --target=i386-pc --boot-directory="$dir/esp" --no-floppy "$loop"
sudo cp vmlinuz initrd esp/
cat >grub.cfg <<'CFG'
set timeout=0
set default=0
menuentry 'test' {
    search --no-floppy --file --set=root /vmlinuz
    linux /vmlinuz console=ttyS0,115200 quiet panic=1
    initrd /initrd
}
CFG
sudo cp grub.cfg esp/grub/
sudo umount esp
sudo losetup -d "$loop"
loop=
boot_guest() {
    local name=$1 expected=$2
    shift 2
    timeout 110 qemu-system-x86_64 -machine q35,accel=tcg,smm=on -cpu max -m 768 -nic none -display none -monitor none -no-reboot \
        -serial file:"$name.log" -drive file=boot.img,format=raw,snapshot=on "$@" || { tail -c 2048 "$name.log"; return 1; }
    grep -Fq "DRW-LINUX-OK-$expected" "$name.log" || { tail -c 2048 "$name.log"; return 1; }
    echo "$name independent kernel and initramfs boot passed ($expected)"
}
dd if=boot.img of=core.bin bs=1M skip=1 count=1 status=none
python3 -B - <<'CHECK'
import boot_safety,replacement as z
assert boot_safety.bios('boot.img','core.bin',z.check)
print('Verified real BIOS MBR and EF02 evidence')
CHECK
boot_guest grub-pc BIOS
export MTOOLS_SKIP_CHECK=1
esp=boot.img@@$((4096*512))
for module in normal part_gpt fat linux; do mtype -i "$esp" "::/grub/i386-pc/$module.mod" >/dev/null; done
mmd -i "$esp" ::EFI ::EFI/BOOT ::EFI/ubuntu ::loader ::loader/entries
efi_guest() {
    cp "/usr/share/OVMF/OVMF_VARS_4M$3.fd" vars.fd
    boot_guest "$1" "$2" -global driver=cfi.pflash01,property=secure,value=on \
        -drive if=pflash,format=raw,unit=0,readonly=on,file="/usr/share/OVMF/OVMF_CODE_4M$3.fd" \
        -drive if=pflash,format=raw,unit=1,file=vars.fd
}
printf 'title Test\nlinux /vmlinuz\ninitrd /initrd\noptions console=ttyS0,115200 quiet panic=1\n' >test.conf
mcopy -i "$esp" test.conf ::loader/entries/
mcopy -i "$esp" bundle/usr/lib/systemd/boot/efi/systemd-bootx64.efi ::EFI/BOOT/BOOTX64.EFI
efi_guest systemd-boot EFI ''
grub=bundle/usr/lib/grub/x86_64-efi-signed/grubx64.efi.signed
shim=bundle/usr/lib/shim/shimx64.efi.signed.latest
test -e "$shim" || shim=bundle/usr/lib/shim/shimx64.efi.signed
for file in "$grub" "$shim" vmlinuz; do sbverify --list "$file"; done
mcopy -o -i "$esp" "$grub" ::EFI/BOOT/BOOTX64.EFI
mcopy -i "$esp" grub.cfg ::EFI/ubuntu/
mcopy -i "$esp" grub.cfg ::EFI/BOOT/
efi_guest grub-efi EFI ''
mcopy -o -i "$esp" "$shim" ::EFI/BOOT/BOOTX64.EFI
mcopy -i "$esp" "$grub" ::EFI/BOOT/grubx64.efi
python3 -B - "$esp" <<'CHECK'
import sys,replacement as z
for name in ['BOOTX64.EFI','grubx64.efi']:
    assert z.verify_efi(sys.argv[1],'/EFI/BOOT/'+name,sys.argv[1])
print('Checked PE structure of real shim and GRUB')
CHECK
efi_guest shim-grub SECURE .ms
# Exercise sbverify --cert against public EFI bytes re-signed with a test-only identity.
cp "$dir/vmlinuz" "$dir/unsigned-test"
openssl req -new -x509 -newkey rsa:2048 -nodes -subj /CN=DRW-test -keyout fixture.key -out fixture.pem -days 1
sbsign --key fixture.key --cert fixture.pem --output test.efi unsigned-test
sbverify --cert fixture.pem test.efi
if sbverify --cert fixture.pem unsigned-test; then exit 1; fi
