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
Version: 0.5.0~beta
Architecture: all
Section: admin
Priority: optional
Maintainer: Local Build <maintainer@example.invalid>
Depends: pve-manager, python3 (>= 3.10), zfsutils-linux, gdisk, dosfstools, mtools, util-linux, udev, systemd, perl
Description: Disk replacement wizard for Proxmox VE (evaluation)
 Server-side UI overlay and API. Run disk-replace-wizard-plugin enable to activate.
''')
        write('DEBIAN/postinst','''#!/bin/sh
set -eu
if [ "$1" = configure ]; then
    /usr/sbin/disk-replace-wizard-plugin init-state
    systemctl daemon-reload
    echo "Disk Replace Wizard 0.5.0-beta | disk-replace-wizard-plugin check && disk-replace-wizard-plugin enable"
fi
''',0o755)
        write('DEBIAN/prerm','''#!/bin/sh
set -eu
case "$1" in
    remove|upgrade|deconfigure) /usr/sbin/disk-replace-wizard-plugin disable ;;
esac
''',0o755)
        write('DEBIAN/postrm','''#!/bin/sh
set -eu
if [ -d /run/systemd/system ]; then systemctl daemon-reload; fi
''',0o755)
        for name in ('DiskReplaceWizard.pm','api.pl','replacement.py','drw_ledger.py','install.py','locales.json','ui.js'):
            write('usr/lib/disk-replace-wizard/'+name,(HERE/name).read_bytes())
        write('usr/lib/systemd/system/disk-replace-wizard-render.service',(HERE/'disk-replace-wizard-render.service').read_bytes())
        for cmd,file in [('disk-replace-wizard-plugin','install.py'),('disk-replace-wizard','replacement.py')]:
            write('usr/sbin/'+cmd,'#!/bin/sh\nexec /usr/bin/python3 -I /usr/lib/disk-replace-wizard/'+file+' "$@"\n',0o755)
        # Keep repository owner names and remote badge URLs out of the installed docs.
        readme=(HERE/'README.md').read_text(encoding='utf-8')
        offline='''# Disk Replace Wizard

See GUIDE.pt-PT.md for instructions in Portuguese. Use the release assets
and checksums from your trusted repository. This package is unsigned.

'''
        offline+='## Install'+readme.split('## Install',1)[1].split('## Build and test',1)[0]
        offline=offline.split('### 1. Download',1)[0]+offline[offline.index('On the node, review'):]
        offline=offline.replace('### 2. Install','### 1. Install').replace('### 3. Activate','### 2. Activate')
        offline=offline.replace('Read the [validation scope](docs/VALIDATION.md).','See docs/VALIDATION.md.')
        write('usr/share/doc/disk-replace-wizard/README.md',offline)
        for doc in ('GUIDE.pt-PT.md','SECURITY.md','LICENSE','BRANDING.md','RELEASE.md','docs/VALIDATION.md','docs/logo.svg'):
            write('usr/share/doc/disk-replace-wizard/'+doc,(HERE/doc).read_bytes())
        write('DEBIAN/md5sums',''.join(hashlib.md5(p.read_bytes()).hexdigest()+'  '+str(p.relative_to(base))+'\n'
                                        for p in sorted((base/'usr').rglob('*')) if p.is_file()))
        for directory in base.rglob("*"):
            if directory.is_dir(): directory.chmod(0o755)
        base.chmod(0o755)
        subprocess.run(['dpkg-deb','--root-owner-group','-Zxz','--build',str(base),str(out)],check=True)

if __name__=='__main__':
    create(Path(sys.argv[1]).resolve())
