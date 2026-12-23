#!/usr/bin/python3
"""Build a server-only Debian add-on. No network or root needed."""
import tempfile
import subprocess
from pathlib import Path
import sys
import hashlib

HERE=Path(__file__).resolve().parent
def create(out):
    with tempfile.TemporaryDirectory() as tmp:
        base=Path(tmp)/'disk-replace-wizard'
        base.mkdir(mode=0o755)
        def write(dest,data,mode=0o644):
            p=base/dest
            p.parent.mkdir(exist_ok=True,parents=True)
            p.write_bytes(data if isinstance(data,bytes) else data.encode())
            p.chmod(mode)
        write('DEBIAN/control','''Package: disk-replace-wizard
Version: 1.1.0~beta
Architecture: all
Section: admin
Priority: optional
Maintainer: Local Build <maintainer@example.invalid>
Depends: pve-manager, python3 (>= 3.10), zfsutils-linux, gdisk, dosfstools, mtools, util-linux, udev, systemd, perl
Suggests: efibootmgr, sbsigntool, initramfs-tools-core
Description: Disk replacement wizard for Proxmox VE (evaluation)
 Server-side UI overlay and API. Automatically enabled read-only on compatible nodes.
''')
        write('DEBIAN/postinst','''#!/bin/sh
set -eu
case "$1" in
    configure)
        /usr/sbin/disk-replace-wizard-plugin init-state
        systemctl daemon-reload
        /usr/sbin/disk-replace-wizard-plugin package-configure
        ;;
    abort-upgrade|abort-remove|abort-deconfigure)
        /usr/sbin/disk-replace-wizard-plugin package-restore
        ;;
esac
''',0o755)
        write('DEBIAN/prerm','''#!/bin/sh
set -eu
case "$1" in
    failed-upgrade)
        echo "Disk Replace Wizard stopped the upgrade. Check pending work and the previous package error." >&2
        exit 1 ;;
    upgrade|remove|deconfigure)
        /usr/sbin/disk-replace-wizard-plugin package-detach
        if [ "$1" = remove ] && [ -d /run/systemd/system ]; then
            systemctl disable --now disk-replace-wizard-export.timer
        fi ;;
esac
''',0o755)
        write('DEBIAN/postrm','''#!/bin/sh
set -eu
if [ -d /run/systemd/system ]; then systemctl daemon-reload; fi
if [ "$1" = remove ] || [ "$1" = purge ]; then
    rm -f /var/lib/disk-replace-wizard-maintenance/detached /var/lib/disk-replace-wizard-maintenance/apt-detached /var/lib/disk-replace-wizard-maintenance/installing
fi
if [ "$1" = purge ]; then rm -f /etc/disk-replace-wizard.disabled; fi
''',0o755)
        for name in ('DiskReplaceWizard.pm','api.pl','replacement.py','drw_ledger.py','boot_safety.py','writer_guard.py','install.py','locales.json','ui.js'):
            write('usr/lib/disk-replace-wizard/'+name,(HERE/name).read_bytes())
        write('usr/lib/systemd/system/disk-replace-wizard-render.service',(HERE/'disk-replace-wizard-render.service').read_bytes())
        for suffix in ('timer','service'):
            unit='disk-replace-wizard-export.'+suffix
            write('usr/lib/systemd/system/'+unit,(HERE/unit).read_bytes())
        write('usr/lib/disk-replace-wizard/apt-maint',(HERE/'packaging/apt-maint').read_bytes(),0o755)
        import json
        directory=base/'usr/lib/disk-replace-wizard'
        write('usr/lib/disk-replace-wizard/manifest.json',json.dumps({p.name:hashlib.sha256(p.read_bytes()).hexdigest()
            for p in directory.iterdir()},sort_keys=True))
        unit='disk-replace-wizard-recover.service'
        write('usr/lib/systemd/system/'+unit,(HERE/unit).read_bytes())
        wants=base/'usr/lib/systemd/system/multi-user.target.wants'
        wants.mkdir()
        (wants/unit).symlink_to('../'+unit)
        write('etc/apt/apt.conf.d/85disk-replace-wizard',(HERE/'packaging/85disk-replace-wizard').read_bytes())
        for cmd,file in [('disk-replace-wizard-plugin','install.py'),('disk-replace-wizard','replacement.py')]:
            write('usr/sbin/'+cmd,'#!/bin/sh\nexec /usr/bin/python3 -I /usr/lib/disk-replace-wizard/'+file+' "$@"\n',0o755)
        # Keep remote badges out of the installed README.
        readme=(HERE/'README.md').read_text(encoding='utf-8')
        offline='''# Disk Replace Wizard

See GUIDE.pt-PT.md for signed APT setup and installation instructions.

''' + '### 2. Install'+readme.split('### 2. Install',1)[1].split('## Build and test',1)[0]
        offline=offline.replace('Read the [validation scope](docs/VALIDATION.md).','See docs/VALIDATION.md.')
        write('usr/share/doc/disk-replace-wizard/README.md',offline)
        for doc in ('GUIDE.pt-PT.md','SECURITY.md','LICENSE','BRANDING.md','RELEASE.md','docs/VALIDATION.md','docs/logo.svg'):
            write('usr/share/doc/disk-replace-wizard/'+doc,(HERE/doc).read_bytes())
        write('DEBIAN/md5sums',''.join(hashlib.md5(p.read_bytes()).hexdigest()+'  '+str(p.relative_to(base))+'\n'
                                        for p in sorted(base.rglob('*')) if p.is_file() and 'DEBIAN' not in p.parts))
        for directory in base.rglob("*"):
            if directory.is_dir(): directory.chmod(0o755)
        base.chmod(0o755)
        subprocess.run(['dpkg-deb','--root-owner-group','-Zxz','--build',str(base),str(out)],check=True)

if __name__=='__main__':
    create(Path(sys.argv[1]).resolve())
