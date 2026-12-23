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
# Move a persistent-looking alias *after* validation, before child open.
# The other loop is read only and backed by a separate private image.
truncate -s 256M "$tmp/control"
control=$(sudo losetup --read-only --find --show "$tmp/control")
[[ $control =~ ^/dev/loop[0-9]+$ ]]
cleanup_controls() {
    if [[ $(cat "/sys/class/block/${control##*/}/loop/backing_file") == "$tmp/control" ]]; then
        sudo losetup --detach "$control"
    fi
    cleanup_fixture
}
trap cleanup_controls EXIT
sudo /usr/bin/python3 -I -B - "$loop" "$control" "$tmp" <<'PY'
import os,secrets,subprocess,sys
from pathlib import Path
sys.path.insert(0,str(Path.cwd()))
import writer_guard as guard
target,control,tmp=sys.argv[1:]
alias=Path(tmp)/'selected'
alias.symlink_to(target)
folder=Path('/sys/class/block',Path(target).name)
disk={'kname':folder.name,'maj:min':(folder/'dev').read_text().strip(),'diskseq':(folder/'diskseq').read_text().strip()}
entry=guard.capture(str(alias),disk)
fd=guard.pin(entry)
alias.unlink()
alias.symlink_to(control)
try:
    guard.pin(entry)
except RuntimeError:
    pass
else:
    raise AssertionError('Accepted substituted loop')
os.close(fd)
# Validate the actual service filter on a harmless command, never run a disk writer.
cmd=guard.service('drw-'+secrets.token_hex(16)+'-1.service',[entry],['sgdisk','--verify',str(alias)])
trial=subprocess.run(cmd,capture_output=True,text=True)
assert trial.returncode!=0 and 'Unverified device' in trial.stderr,trial
alias.unlink()
alias.symlink_to(target)
subprocess.run(cmd,check=True)
print('Late alias swap refused and unchanged loop verified inside kernel device policy')
PY
