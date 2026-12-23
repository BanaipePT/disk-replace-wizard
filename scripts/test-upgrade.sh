#!/usr/bin/env bash
# Run only in a disposable, offline Debian container on the hosted runner.
set -euo pipefail
if [[ ${1:-} != --inside ]]; then
    [[ ${GITHUB_ACTIONS:-} == true && ${RUNNER_ENVIRONMENT:-} == github-hosted ]]
    docker run --rm --network none --security-opt=no-new-privileges \
      -v "$PWD/_site/apt:/repo:ro" -v "$PWD/scripts/test-upgrade.sh:/fixture:ro" \
      python:3.11-slim-bookworm@sha256:239247b4474bd06f64928957080b8b3f0e6b889288c1d1c9cbe77ad489628254 bash /fixture --inside
    exit
fi
[[ -f /.dockerenv && -f /repo/dists/beta/InRelease && $0 == /fixture ]]
export DEBIAN_FRONTEND=noninteractive LC_ALL=C
pkg=disk-replace-wizard
ctl=disk-replace-wizard-plugin
mkdir -p /tmp/stubs/DEBIAN /usr/share/perl5/PVE/API2 /usr/share/pve-manager/js \
    /usr/share/javascript/proxmox-widget-toolkit /etc/systemd/system
cat > /tmp/stubs/DEBIAN/control <<'EOF'
Package: drw-test-dependencies
Version: 1
Architecture: all
Maintainer: Test <test@example.invalid>
Provides: pve-manager, python3 (= 3.11.0), zfsutils-linux, gdisk, dosfstools, mtools, util-linux, udev, systemd, perl
Description: Synthetic dependencies for offline package lifecycle tests
EOF
dpkg-deb --build /tmp/stubs /tmp/stubs.deb
dpkg -i /tmp/stubs.deb
ln -sf /usr/local/bin/python3 /usr/bin/python3
for app in pveversion zpool lsblk wipefs findmnt sgdisk fsck.fat mdir mtype blockdev udevadm proxmox-boot-tool; do
    command -v "$app" >/dev/null || ln -s /bin/true "/usr/bin/$app"
done
for app in pveproxy pvedaemon pvesh; do
    printf '#!/usr/bin/perl\n' > "/usr/bin/$app"
    chmod 755 "/usr/bin/$app"
done
# Only substitute the plugin's isolated PVE route probe. Keep real Perl for dpkg.
mv /usr/bin/perl /usr/bin/perl.real
cat >/usr/bin/perl <<'EOF'
#!/bin/sh
case "$*" in
    *-MDiskReplaceWizard*) echo diskreplacewizard ;;
    *) exec /usr/bin/perl.real "$@" ;;
esac
EOF
chmod 755 /usr/bin/perl
cat >/usr/bin/systemctl <<'EOF'
#!/usr/bin/python3
import os,sys,subprocess,time,shutil
from pathlib import Path
action,*opts=sys.argv[1:]
pid=Path('/run/mock-pid')
if action=='show':
    if '--property=InvocationID' in opts: print('a'*32)
    elif '--property=MainPID' in opts: print(pid.read_text())
    else: print('argv[]=/usr/bin/'+opts[0].split('.')[0]+' start ;')
elif action=='is-active': print('active')
elif action=='restart' and opts[0]=='pveproxy.service':
    if pid.exists():
        os.kill(int(pid.read_text()),15)
        pid.unlink()
    enabled=Path('/etc/systemd/system/pveproxy.service.d/85-disk-replace-wizard.conf').exists()
    with open('/tmp/restarts','a') as log:
        print('wizard' if enabled else 'vendor',file=log)
    if enabled:
        Path('/run/disk-replace-wizard').mkdir(mode=0o700,exist_ok=True)
        for name in ('pveproxy','pvedaemon'):
            Path('/run/disk-replace-wizard/route-'+name+'-'+'a'*32).write_text('diskreplacewizard\n')
        subprocess.run(['/usr/sbin/disk-replace-wizard-plugin','render'],check=True)
        dst=Path('/run/proxy/usr/share/pve-manager/js')
        dst.mkdir(parents=True,exist_ok=True)
        shutil.copy('/run/disk-replace-wizard-ui/pvemanagerlib.js',dst)
        # Model the process-specific /proc/PID/root view without any host mounts.
        child=subprocess.Popen([sys.executable,'-c','import os,time; os.chroot("/run/proxy"); time.sleep(300)'],
                               stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        for _ in range(100):
            if os.readlink('/proc/%s/root'%child.pid)=='/run/proxy': break
            time.sleep(.02)
        pid.write_text(str(child.pid))
EOF
chmod 755 /usr/bin/systemctl
echo 'package PVE::API2::Nodes::Nodeinfo;' >/usr/share/perl5/PVE/API2/Nodes.pm
echo ZFSDetail >/usr/share/javascript/proxmox-widget-toolkit/proxmoxlib.js
echo '/* original */' >/usr/share/pve-manager/js/pvemanagerlib.js
sha256sum /usr/share/pve-manager/js/pvemanagerlib.js /usr/share/perl5/PVE/API2/Nodes.pm >/tmp/original
mkdir /tmp/sources
sed 's|^URIs: .*|URIs: file:/repo/|' /repo/disk-replace-wizard.sources >/tmp/sources/wizard.sources
printf 'Dir::Etc::sourcelist "-";\nDir::Etc::sourceparts "/tmp/sources";\n' > /tmp/apt.conf
export APT_CONFIG=/tmp/apt.conf
apt-get update
version() { test "$(dpkg-query -W -f='${Version}' "$pkg")" = "$1"; }
active() {
    "$ctl" status |tee /tmp/status
    grep -q '^Read-only' /tmp/status
    grep -q 'overlay verified' /tmp/status
    sha256sum -c /tmp/original
}
apt-get install -y "$pkg=0.7.0~beta"
"$ctl" enable --lab-writes
touch /run/disk-replace-wizard/test.boot
if apt-get -y upgrade; then echo 'Pending operation did not veto upgrade'; exit 1; fi
version 0.7.0~beta
rm /run/disk-replace-wizard/test.boot
: > /tmp/restarts
# No plugin commands between the legacy package and apt-get upgrade.
apt-get -y upgrade
version 1.1.0~beta
test "$(cat /tmp/restarts)" = $'vendor\nwizard'
active
# A toolkit-only transaction must restore the overlay without running wizard postinst.
mkdir -p /tmp/toolkit/DEBIAN
cat >/tmp/toolkit/DEBIAN/control <<'EOF'
Package: proxmox-widget-toolkit
Version: 1
Architecture: all
Maintainer: Test <test@example.invalid>
Description: Mock toolkit
EOF
cat >/tmp/toolkit/DEBIAN/preinst <<'EOF'
#!/bin/sh
test ! -e /etc/systemd/system/pveproxy.service.d/85-disk-replace-wizard.conf
EOF
chmod 755 /tmp/toolkit/DEBIAN/preinst
dpkg-deb --build /tmp/toolkit /tmp/proxmox-widget-toolkit_1_all.deb
: > /tmp/restarts
apt-get -y install /tmp/proxmox-widget-toolkit_1_all.deb
test "$(cat /tmp/restarts)" = $'vendor\nwizard'
active
"$ctl" disable
apt-get -y --reinstall install "$pkg"
"$ctl" status |grep 'Wizard · disabled'
"$ctl" enable --lab-writes
apt-get -y --reinstall install "$pkg"
active
apt-get -y remove "$pkg"
test -f /var/lib/disk-replace-wizard/schema
test ! -e /etc/apt/apt.conf.d/85disk-replace-wizard
test ! -f /etc/systemd/system/pveproxy.service.d/85-disk-replace-wizard.conf
apt-get -y install "$pkg"
active
apt-get -y remove "$pkg"
for previous in 0.8.0~beta 0.9.0~beta; do
    apt-get -y install "$pkg=$previous"
    apt-get -y upgrade
    version 1.1.0~beta
    active
    apt-get -y remove "$pkg"
done
# The toolkit v1 is still installed. Add manager v1 and the previous signed
# wizard, then upgrade all three together using only apt-get upgrade.
sed -i 's/^Package:.*/Package: pve-manager/' /tmp/toolkit/DEBIAN/control
dpkg-deb --build /tmp/toolkit /tmp/pve-manager_1_all.deb
apt-get -y install /tmp/pve-manager_1_all.deb "$pkg=1.0.0~beta"
active
"$ctl" enable --lab-writes
echo 'deb [signed-by=/repo/archive.gpg] file:/repo/fixtures ./' > /tmp/sources/fixtures.list
apt-get update
touch /run/disk-replace-wizard/test.boot
if apt-get -y upgrade; then echo 'Mixed pending veto failed'; exit 1; fi
version 1.0.0~beta
for name in pve-manager proxmox-widget-toolkit; do
    test "$(dpkg-query -W -f='${Version}' "$name")" = 1
done
rm /run/disk-replace-wizard/test.boot
: > /tmp/restarts
apt-get -y upgrade
version 1.1.0~beta
for name in pve-manager proxmox-widget-toolkit; do
    test "$(dpkg-query -W -f='${Version}' "$name")" = 2
done
test "$(cat /tmp/restarts)" = $'vendor\nwizard'
test ! -e /run/disk-replace-wizard/apt-detached
test ! -e /run/disk-replace-wizard/detached
active
test ! -e /var/lib/disk-replace-wizard-maintenance/apt-detached
"$ctl" apt-detach
rm -f /run/disk-replace-wizard/route-*
"$ctl" restore-integration
active
echo 'Combined manager, toolkit and wizard upgrade passed'
apt-get -y remove "$pkg"
apt-get -y install "$pkg=1.0.0~beta"
"$ctl" disable
apt-get -y upgrade
version 1.1.0~beta
"$ctl" status |grep 'Wizard · disabled'
"$ctl" enable
apt-get -y remove "$pkg"
touch /etc/disk-replace-wizard.disabled
apt-get -y install "$pkg=0.6.0~beta"
apt-get -y upgrade
version 1.1.0~beta
"$ctl" status |grep 'Wizard · disabled'
sha256sum -c /tmp/original
echo 'Signed APT upgrade, pending veto, disabled state, read-only reset, removal and fresh activation passed'
