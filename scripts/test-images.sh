#!/usr/bin/env bash
# Unprivileged test. Only use regular files in a private temporary directory.
set -euo pipefail
cd "$(dirname "$0")/.."
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
truncate -s 256M "$tmp/source.img" "$tmp/target.img"
sgdisk -n 1:2048:+1M -t 1:ef02 -n 2:0:+64M -t 2:ef00 -n 3:0:0 -t 3:bf01 "$tmp/source.img"
truncate -s 256M "$tmp/control.img"
sha256sum "$tmp/source.img" "$tmp/control.img" > "$tmp/untouched"
sgdisk --backup="$tmp/template.gpt" "$tmp/source.img"
truncate -s 384M "$tmp/target.img"
sgdisk --load-backup="$tmp/template.gpt" --move-second-header --randomize-guids "$tmp/target.img"
for idx in 1 2 3; do
    get_id() { LC_ALL=C sgdisk -i "$idx" "$1" | awk '/Partition unique GUID:/ {print $4}'; }
    original=$(get_id "$tmp/source.img")
    fresh=$(get_id "$tmp/target.img")
    test -n "$fresh" && test -n "$original" && test "$original" != "$fresh" || exit 1
done
truncate -s 128M "$tmp/esp.img"
mkfs.fat -F 32 "$tmp/esp.img"
python3 -B - "$tmp" <<'PY'
from pathlib import Path
import sys
import replacement as backend
base=Path(sys.argv[1])
print(backend.verify_gpt(str(base/'target.img')))
import re
source=str(base/'source.img')
empty=base/'unused.img'
with empty.open('wb') as out:out.truncate(384*1024**2)
template={'source':[{'log-sec':512}],'source_parts':[],'source_gpt':[]}
for n in (1,2,3):
    report=backend.run('sgdisk','--info='+str(n),source)
    get=lambda name:re.search('^'+name+': ([^ ]+)',report,re.M)[1].splitlines()[0]
    start=int(get('First sector'))
    template['source_gpt'].append((start,(int(get('Last sector'))-start+1)*512,get('Partition GUID code')))
    template['source_parts'].append(get('Partition unique GUID'))
backend.template_guard(source,str(empty),template)
backend.run('mkfs.fat','--offset=4096','-F','32',str(empty),'65536')
try:backend.template_guard(source,str(empty),template)
except backend.Stop:pass
else:raise AssertionError('Residual FAT signature accepted')
esp=str(base/'esp.img')
backend.BOOT_DIR=base
# Only the machine's ZFS-root query is simulated.
run=backend.run
backend.run=lambda *args: 'lab/ROOT/node' if args[0]=='findmnt' else run(*args)
for path in ('EFI','EFI/proxmox','EFI/proxmox/test','EFI/systemd','grub','loader','loader/entries'):
    run('mmd','-i',esp,'::/'+path)
def put(name,data):
    temp=base/'content'
    temp.write_bytes(data)
    run('mcopy','-o','-i',esp,str(temp),'::/'+name)
# PE fixtures are intentionally unsigned. The separate firmware job exercises Secure Boot.
backend.boot_safety.signed=lambda *args: 'synthetic-only'
app=bytearray(1024)
app[:2]=b'MZ'
app[60]=64
app[64:70]=b'PE\x00\x00\x64\x86'
app[88:90]=b'\x0b\x02'
app[156]=10
import struct
struct.pack_into('<H',app,70,1)
struct.pack_into('<HH',app,84,240,2)
struct.pack_into('<I',app,104,4096)
struct.pack_into('<I',app,148,512)
struct.pack_into('<IIII',app,336,512,4096,512,512)
struct.pack_into('<I',app,364,0x60000020)
for name in ('EFI/proxmox/grubx64.efi','EFI/proxmox/shimx64.efi','EFI/systemd/systemd-bootx64.efi'):
    put(name,app)
for name in ('vmlinuz-test','initrd.img-test'):
    data=name.encode()+bytes(range(256))*1024
    (base/name).write_bytes(data)
    for folder in ('EFI/proxmox/test/',):
        put(folder+name,data)
put('grub/grub.cfg',b'menuentry "PVE" {\n linux /EFI/proxmox/test/vmlinuz-test root=ZFS=lab/ROOT/node\n initrd /EFI/proxmox/test/initrd.img-test\n}\n')
put('loader/loader.conf',b'default proxmox-*\n')
put('loader/entries/proxmox-test.conf',b'linux /EFI/proxmox/test/vmlinuz-test\ninitrd /EFI/proxmox/test/initrd.img-test\noptions root=ZFS=lab/ROOT/node\n')
import shutil
backend.UUID_DIR=base
shutil.copyfile(esp,base/'CAFE-0101')
import hashlib
peer=base/'CAFE-0101'
def digest(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b''):
            h.update(chunk)
    return h.digest()
reference=digest(peer)
run('fsck.fat','-n',esp)
for mode,loader in [('UEFI','systemd-boot'),('UEFI','GRUB'),('BIOS','GRUB')]:
    cfg=dict(mode=mode,loader=loader,secure=mode=='UEFI' and loader=='GRUB',uuid='CAFE-0101',versions={'CAFE-0101':['test']})
    f=dict(boot=cfg,root_dataset='lab/ROOT/node',topology=dict(pool='lab'))
    backend.verify_files(esp,f)
    name='EFI/proxmox/test/'+'initrd.img-test'
    original=(base/'initrd.img-test').read_bytes()
    for bad in (original[:-1],b'X'+original[1:],b'',original+b'X'):
        put(name,bad)
        try:
            backend.verify_files(esp,f)
        except backend.Stop:
            pass
        else:
            raise AssertionError('Accepted changed initrd')
    put(name,original)
    assert digest(peer)==reference
print('Verified larger GPT, residual signatures, FAT, binary pairs and 12 changed initrds. No physical boot.')
PY
sha256sum -c "$tmp/untouched"
