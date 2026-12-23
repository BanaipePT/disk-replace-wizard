#!/usr/bin/env bash
# GitHub-hosted CI only. No physical devices. Read-only mapping of a new private fixture.
set -euo pipefail
[[ ${GITHUB_ACTIONS:-} == true && ${RUNNER_ENVIRONMENT:-} == github-hosted ]]
tmp=$(mktemp -d)
image="$tmp/fixture.img"
trap 'rm -rf -- "$tmp"' EXIT
truncate -s 256M "$image"
sgdisk -n 1:2048:+1M -t 1:ef02 -n 2:0:+64M -t 2:ef00 -n 3:0:0 -t 3:bf01 "$image"
loop=$(sudo losetup --read-only --find --show --partscan "$image")
[[ $loop =~ ^/dev/loop[0-9]+$ ]]
cleanup_fixture() {
    if [[ $(cat "/sys/class/block/${loop##*/}/loop/backing_file") == "$image" ]]; then
        sudo losetup --detach "$loop"
    fi
    rm -rf -- "$tmp"
}
trap cleanup_fixture EXIT
sudo udevadm settle --timeout=15
sudo /usr/bin/python3 -I -B - "$loop" "$image" <<'PY'
import os,sys,stat,subprocess
from pathlib import Path
sys.path.insert(0,str(Path.cwd()))
import replacement as z
loop,image=sys.argv[1:]
def metadata(dev):
    name=Path(dev).name
    info=Path('/sys/class/block',name)
    assert stat.S_ISBLK(os.stat(dev).st_mode)
    return {'kname':name,'maj:min':(info/'dev').read_text().strip()}
base=Path('/sys/class/block',Path(loop).name)
assert (base/'loop/backing_file').read_text().strip()==image
assert (base/'ro').read_text().strip()=='1'
f=dict(destination=loop,device=dict(metadata(loop),diskseq=(base/'diskseq').read_text().strip()))
for step,n in (('GPT',0),('ZFS',3),('format',2),('init',2)):
    dev=loop+('p'+str(n) if n else '')
    part=metadata(dev) if n else None
    with z.reservation(f,dev,part):
        for path in {loop,dev}:
            subprocess.run([sys.executable,'-I','-c',"""
import fcntl,os,sys
fd=os.open(sys.argv[1],os.O_RDONLY)
try: fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
except BlockingIOError: sys.exit(0)
sys.exit(1)
""",path],check=True)
    assert not z.HELD
    print(step,'raw read allowed, competing cooperative lock refused, descriptors released')
PY
