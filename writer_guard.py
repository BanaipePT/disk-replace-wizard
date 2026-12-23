"""Restrict a lab writer and all of its descendants to approved block numbers."""
import errno
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import struct
import sys

BLKGETDISKSEQ = 0x80081280
STD = ('null','zero','random','urandom','tty','ptmx')


def require(ok):
    if not ok:
        raise RuntimeError('Unverified device or writer isolation')


def capture(path, disk, part=None):
    dev=part or disk
    number=dev['maj:min']
    require(re.fullmatch('[0-9]+:[0-9]+',number))
    return dict(path=path, node='/dev/'+dev['kname'], number=number, seq=int(disk['diskseq']))


def pin(entry):
    fd=os.open(entry['path'],os.O_RDONLY|os.O_NONBLOCK|os.O_CLOEXEC)
    try:
        info=os.fstat(fd)
        require(stat.S_ISBLK(info.st_mode) and
                f'{os.major(info.st_rdev)}:{os.minor(info.st_rdev)}'==entry['number'] and
                os.path.realpath(entry['path'])==entry['node'] and
                struct.unpack('=Q',fcntl.ioctl(fd,BLKGETDISKSEQ,bytes(8)))[0]==entry['seq'])
        return fd
    except BaseException:
        os.close(fd)
        raise


def service(unit,devices,cmd):
    require(devices and re.fullmatch('drw-[a-f0-9]{32}-[0-9]+[.]service',unit))
    rules=['block-* r','/dev/zfs rw']+['/dev/'+name+' rw' for name in STD]
    rules+=['/dev/block/'+d['number']+' rw' for d in devices]
    return ['/usr/bin/systemd-run','--quiet','--wait','--pipe','--collect','--unit='+unit,
            '--property=Type=exec','--property=KillMode=control-group','--property=ExitType=cgroup',
            '--property=DevicePolicy=strict','--property=NoNewPrivileges=yes',
            *['--property=DeviceAllow='+r for r in rules],
            '--','/usr/bin/python3','-I',str(Path(__file__).resolve()),json.dumps(devices),*cmd]


def enforce():
    # /dev/full is harmless to open read-only and deliberately absent from
    # the allowlist. Refuse even a root service if the kernel filter is absent.
    try:
        fd=os.open('/dev/full',os.O_RDONLY)
    except OSError as exc:
        require(exc.errno==errno.EPERM)
    else:
        os.close(fd)
        raise RuntimeError('Device filter inactive')


if __name__=='__main__':
    enforce()
    devices=json.loads(sys.argv[1])
    cmd=sys.argv[2:]
    require(cmd[0] in ('sgdisk','zpool','proxmox-boot-tool'))
    # Hold the authorized devices through exec, even on client disconnect.
    for entry in devices:
        os.set_inheritable(pin(entry),True)
    os.execvpe(cmd[0],cmd,dict(PATH='/usr/sbin:/usr/bin:/sbin:/bin',HOME='/root',LC_ALL='C'))
