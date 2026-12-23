#!/usr/bin/python3 -I
"""Disk Replace Wizard server add-on. Never edit vendor scripts, Perl modules or web assets."""
import argparse
import contextlib
import fcntl
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
sys.dont_write_bytecode=True
sys.path.insert(0,str(Path(__file__).resolve().parent))
import drw_ledger as ledger


ROOT=Path('/usr/lib/disk-replace-wizard')
HERE=Path(__file__).resolve().parent
RUNTIME=Path('/run/disk-replace-wizard-ui')
STATE=Path('/run/disk-replace-wizard')
DISABLED=Path('/etc/disk-replace-wizard.disabled')
EXPORT=Path('/mnt/disk-replace-wizard-export')
SYSTEM=Path('/etc/systemd/system')
PM=Path('/usr/share/perl5/PVE/API2/Nodes.pm')
JS=Path('/usr/share/pve-manager/js/pvemanagerlib.js')
TK=Path('/usr/share/javascript/proxmox-widget-toolkit/proxmoxlib.js')
SERVICES=('pvedaemon','pveproxy')
NAME='85-disk-replace-wizard.conf'
MARK='# Disk Replace Wizard server add-on v4'
ENV={'PATH':'/usr/sbin:/usr/bin:/sbin:/bin','LC_ALL':'C','HOME':'/root'}


def require(ok,msg):
    if not ok:
        raise RuntimeError(msg)


def run(*a):
    return subprocess.run(a,check=True,env=ENV,stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE,text=True,timeout=140).stdout.strip()


def put(p,b):
    with tempfile.NamedTemporaryFile(dir=p.parent,delete=False) as tmp:
        tmp.write(b)
        os.fchmod(tmp.fileno(),0o644)
        tmp.flush()
        os.fsync(tmp.fileno())
    os.replace(tmp.name,p)
    ledger.sync_dir(p.parent)


def bundle():
    catalog=json.loads((HERE/'locales.json').read_text(encoding='utf8'))
    require(all(set(v)==set(catalog['en']) and all(v.values()) for v in catalog.values()),'Locales')
    ui=(HERE/'ui.js').read_bytes()
    require(ui.count(b'/*DRW_LANG*/{}')==1,'UI')
    return ui.replace(b'/*DRW_LANG*/{}',json.dumps(catalog,ensure_ascii=True).encode())


def vendor():
    js=JS.read_bytes()
    pm=PM.read_bytes()
    require(b'package PVE::API2::Nodes::Nodeinfo;' in pm,'Nodes.pm')
    for src in (js,pm):
        require(b'_ZFS_PATCH' not in src and b'zfsreplace' not in src and b'diskreplacewizard' not in src,'Remove legacy Disk Replace Wizard first')
    require(b'ZFSDetail' in TK.read_bytes()+js,'ZFSDetail')
    require(not Path(str(JS)+'.br').exists(),'Unsupported .br')
    gz=Path(str(JS)+'.gz')
    if gz.exists():
        require(gzip.decompress(gz.read_bytes())==js,'Vendor gzip mismatch')
    return js


def clean_ui():
    require(not RUNTIME.is_symlink(),'Unsafe runtime path')
    for name in ('pvemanagerlib.js','pvemanagerlib.js.gz'):
        (RUNTIME/name).unlink(missing_ok=True)
    if RUNTIME.is_dir() and not any(RUNTIME.iterdir()):
        RUNTIME.rmdir()


def render():
    clean_ui()
    src=vendor()
    payload=src+b'\n/* Disk Replace Wizard runtime */\n'+bundle()+b'\n'
    RUNTIME.mkdir(mode=0o755,exist_ok=True)
    st=RUNTIME.stat()
    require(st.st_uid==os.geteuid() and not st.st_mode & 0o022,'Unsafe runtime permissions')
    put(RUNTIME/'pvemanagerlib.js',payload)
    if Path(str(JS)+'.gz').is_file():
        put(RUNTIME/'pvemanagerlib.js.gz',gzip.compress(payload))


def unit_file(name):
    return SYSTEM/(name+'.service.d')/NAME


def perl_flags(path):
    line=path.read_bytes().splitlines()[0].decode('ascii').strip()
    require(line in ('#!/usr/bin/perl','#!/usr/bin/perl -T'),'Unknown Perl interpreter '+line)
    return ['-T'] if line.endswith(' -T') else []


def dropin(name,flags):
    require(name in SERVICES and flags in ([],['-T']),'Service')
    proxy=name=='pveproxy'
    lines=[MARK]
    if proxy:
        lines+=['[Unit]','Wants=disk-replace-wizard-render.service','After=disk-replace-wizard-render.service','']
    lines+=['[Service]','ExecStart=','ExecStart='+' '.join(
        ['/usr/bin/perl',*flags,'-I/usr/lib/disk-replace-wizard','-MDiskReplaceWizard','/usr/bin/'+name,'start'])]
    if proxy:
        for ext in ('','.gz'):
            lines+=['BindReadOnlyPaths=-/run/disk-replace-wizard-ui/pvemanagerlib.js'+ext+':/usr/share/pve-manager/js/pvemanagerlib.js'+ext]
    return ('\n'.join(lines)+'\n').encode()


def installed(name):
    p=unit_file(name)
    require(not p.is_symlink() and not p.parent.is_symlink(),'Unsafe drop-in path '+str(p))
    if not p.exists():
        return False
    require(p.read_bytes() in (dropin(name,[]),dropin(name,['-T'])),'Unrecognized drop-in '+str(p))
    return True


def service_flags(name):
    path=Path('/usr/bin')/name
    flags=perl_flags(path)
    line=run('systemctl','show',name+'.service','--property=ExecStart','--value')
    commands=re.findall(r'argv\[\]=([^;]+);',line)
    require([x.strip() for x in commands]==[str(path)+' start'],'Non-standard ExecStart '+name)
    require(run('systemctl','is-active',name)=='active',name+' inactive')
    return flags


def check_previous():
    require(not any(Path('/opt').glob('??-zfs/owner')),'Remove previous Disk Replace Wizard version first')
    for name in SERVICES:
        require(not any(unit_file(name).parent.glob('85-??-zfs.conf')),
                'Remove the previous add-on before activation')


def probe():
    vendor()
    bundle()
    check_previous()
    require(HERE==ROOT,'Install the .deb package first')
    for name in ('pveversion','zpool','lsblk','wipefs','findmnt','sgdisk','fsck.fat','mdir','mtype','blockdev','udevadm','proxmox-boot-tool','pvesh','systemctl'):
        require(shutil.which(name,path=ENV['PATH']),name)
    for path in (ROOT,ROOT/'DiskReplaceWizard.pm',ROOT/'api.pl',ROOT/'replacement.py',ROOT/'drw_ledger.py',ROOT/'boot_safety.py',ROOT/'writer_guard.py',ROOT/'install.py',ROOT/'apt-maint',ROOT/'ui.js',ROOT/'locales.json'):
        info=path.lstat()
        require(info.st_uid==0 and not info.st_mode & 0o022 and not stat.S_ISLNK(info.st_mode),str(path))
    manifest=ROOT/'manifest.json'
    st=manifest.lstat()
    require(stat.S_ISREG(st.st_mode) and st.st_uid==0 and not st.st_mode & 0o022,'Unsafe manifest')
    files=json.loads(manifest.read_text())
    require(set(files)=={p.name for p in ROOT.iterdir() if p!=manifest},'Unexpected installation contents')
    for name,digest in files.items():
        require(hashlib.sha256((ROOT/name).read_bytes()).hexdigest()==digest,'Changed file '+name)
    flags=perl_flags(Path('/usr/bin/pvesh'))
    name=os.uname().nodename.split('.')[0]
    result=run('/usr/bin/perl',*flags,'-I/usr/lib/disk-replace-wizard','-MDiskReplaceWizard','/usr/bin/pvesh',
               'usage','/nodes/'+name+'/diskreplacewizard')
    require('diskreplacewizard' in result,'PVE API probe failed')
    print(run('pveversion'), '· API / ZFSDetail OK')


def restart():
    run('systemctl','daemon-reload')
    for name in SERVICES:
        run('systemctl','restart',name+'.service')
        require(run('systemctl','is-active',name)=='active',name+' inactive')


def live_check():
    require((RUNTIME/JS.name).is_file(),
            'Missing UI bundle. Check journalctl -u disk-replace-wizard-render.service')
    for name in SERVICES:
        pid=run('systemctl','show',name+'.service','--property=MainPID','--value')
        require(pid.isdigit() and int(pid)>1,name+' PID')
        invocation=run('systemctl','show',name+'.service','--property=InvocationID','--value')
        require(re.fullmatch('[a-f0-9]{32}',invocation),'Invalid systemd invocation')
        proof=STATE/('route-'+name+'-'+invocation)
        require(not proof.is_symlink() and proof.read_bytes()==b'diskreplacewizard\n','Missing API runtime proof')
        if name=='pveproxy':
            visible=Path('/proc',pid,'root',str(JS).lstrip('/'))
            require(visible.read_bytes()==(RUNTIME/JS.name).read_bytes(),'Runtime UI missing')
            if Path(str(JS)+'.gz').exists():
                require(gzip.decompress(Path(str(visible)+'.gz').read_bytes())==visible.read_bytes(),'Runtime gzip')


def remove_files(names):
    for name in names:
        if installed(name):
            p=unit_file(name)
            p.unlink()
            ledger.sync_dir(p.parent)
            if not any(p.parent.iterdir()):
                p.parent.rmdir()


def enable():
    present=[n for n in SERVICES if installed(n)]
    if present:
        require(len(present)==2,'Incomplete add-on. Run disable.')
        live_check()
        return
    probe()
    flags={name:service_flags(name) for name in SERVICES}
    made=[]
    transaction=maintenance_root()/'installing'
    ledger.atomic(transaction,b'1\n')
    try:
        for name in SERVICES:
            p=unit_file(name)
            p.parent.mkdir(mode=0o755,parents=True,exist_ok=True)
            # Link a fully synced inode without overwriting a third-party file.
            with tempfile.NamedTemporaryFile(dir=p.parent,delete=False) as out:
                temp=Path(out.name)
                out.write(dropin(name,flags[name]))
                os.fchmod(out.fileno(),0o644)
                out.flush()
                os.fsync(out.fileno())
            try:
                os.link(temp,p)
                made.append(name)
            finally:
                temp.unlink(missing_ok=True)
            ledger.sync_dir(p.parent)
        restart()
        live_check()
        transaction.unlink()
        ledger.sync_dir(maintenance_root())
    except BaseException:
        if made:
            remove_files(made)
            restart()
        clean_ui()
        transaction.unlink(missing_ok=True)
        raise


def disable():
    present=[n for n in SERVICES if installed(n)]
    if present:
        remove_files(present)
        restart()
    clean_ui()


@contextlib.contextmanager
def maintenance(recovery=False,emergency=False):
    STATE.mkdir(mode=0o700,exist_ok=True)
    st=STATE.lstat()
    require(stat.S_ISDIR(st.st_mode) and st.st_uid==os.geteuid() and not st.st_mode & 0o077,'Unsafe state')
    with (STATE/'lock').open('a') as f:
        fcntl.flock(f,fcntl.LOCK_EX | fcntl.LOCK_NB)
        if not emergency:
            require(not list(STATE.glob('*.boot')),'Legacy ESP pending. Complete boot first.')
            pending=ledger.active()
            if pending: ledger.writer_idle(pending)
            require(recovery or pending is None,'Pending operation. Review status before maintenance.')
        yield


def invalidate():
    for p in STATE.iterdir():
        if re.fullmatch(r'(?:[0-9a-f]{32}(?:\.ok)?|[0-9a-f]{48}\.web)',p.name):
            p.unlink(missing_ok=True)


def disabled():
    if not os.path.lexists(DISABLED):
        return False
    info=DISABLED.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink==1 and
            info.st_uid==os.geteuid() and not info.st_mode & 0o022 and info.st_size==0,
            'Invalid disabled marker')
    return True


def set_disabled(value):
    if disabled()==value:
        return
    if value:
        with DISABLED.open('xb'):
            pass
    else:
        DISABLED.unlink()
    ledger.sync_dir(DISABLED.parent)


def maintenance_root():
    # Keep package metadata out of the storage journal understood by older readers.
    folder=ledger.ROOT.with_name('disk-replace-wizard-maintenance')
    folder.mkdir(mode=0o700,exist_ok=True)
    ledger.validate(folder,True)
    ledger.sync_dir(folder.parent)
    return folder


def package(action):
    # Old prerm has already detached the integration on 0.6/0.7 migrations.
    # Abort hooks must not interfere with a writer that vetoed maintenance.
    waiting=maintenance_root()/('apt-detached' if action.startswith('apt-') else 'detached')
    # Migrate the previous package's pre-upgrade notification.
    for name in ('apt-detached','detached'):
        old=STATE/name
        if old.exists():
            ledger.validate(old)
            require(old.read_bytes()==b'1','Invalid legacy maintenance marker')
            ledger.atomic(maintenance_root()/name,b'1')
            # APT reads its hooks once, before dpkg unpacks this version.
            # The 1.0 Post-Invoke hook still tests the volatile path.
            if name!='apt-detached' or action=='apt-restore':
                old.unlink()
    if action.endswith('-restore') and not waiting.exists():
        return
    if action=='apt-detach' and not any(installed(n) for n in SERVICES):
        return
    with maintenance():
        (STATE/'lab-writes').unlink(missing_ok=True)
        invalidate()
        present=[n for n in SERVICES if installed(n)]
        if action in ('package-detach','apt-detach'):
            if present:
                ledger.atomic(waiting,b'1')
            disable()
            return
        if action=='package-configure' and (maintenance_root()/'apt-detached').exists():
            # APT may configure the UI toolkit after this package.
            waiting.unlink(missing_ok=True)
            return
        if disabled():
            disable()
            print('Disk Replace Wizard remains disabled')
        else:
            if present:
                disable()
            try:
                enable()
            except (OSError,ValueError,RuntimeError,subprocess.SubprocessError) as error:
                # enable() removes its own drop-ins and attempts vendor restart.
                # A failed rollback is fatal. A compatible native UI can keep running.
                require(not any(installed(n) for n in SERVICES),'Rollback incomplete')
                for name in SERVICES:
                    require(run('systemctl','is-active',name)=='active',name+' inactive after rollback')
                print('WARNING: Disk Replace Wizard inactive. Check compatibility with '
                      'disk-replace-wizard-plugin check. '+str(error),file=sys.stderr)
            else:
                print('Disk Replace Wizard enabled (read-only)')
        waiting.unlink(missing_ok=True)
        ledger.sync_dir(maintenance_root())


def restore_integration():
    ledger.check_root()
    require(run('dpkg-query','-W','-f=${Status}','disk-replace-wizard')=='install ok installed',
            'Incomplete package transaction. Complete dpkg configuration first.')
    markers=[maintenance_root()/x for x in ('installing','apt-detached','detached') if (maintenance_root()/x).exists()]
    if not markers:
        return
    with maintenance():
        for path in markers:
            ledger.validate(path)
            require(path.read_bytes().strip()==b'1','Invalid recovery marker')
        (STATE/'lab-writes').unlink(missing_ok=True)
        invalidate()
        disable()
        if not disabled():
            enable()
        for path in markers: path.unlink(missing_ok=True)
        ledger.sync_dir(maintenance_root())


def export_records():
    """Export validated durable records only, to an administrator-mounted private volume."""
    ledger.check_root()
    require(EXPORT.resolve(strict=True)==EXPORT and EXPORT.is_mount()
            and EXPORT.stat().st_dev!=ledger.ROOT.stat().st_dev,'Separate export mount required')
    ledger.validate(EXPORT,True)
    with contextlib.ExitStack() as stack:
        # Keep the mount pinned; never fall back to writing below a missing mount.
        fd=os.open(EXPORT,os.O_DIRECTORY|os.O_NOFOLLOW|os.O_RDONLY)
        stack.callback(os.close,fd)
        bound=Path('/proc/self/fd')/str(fd)
        require(os.fstat(fd).st_dev!=ledger.ROOT.stat().st_dev and
                os.path.samestat(os.fstat(fd),EXPORT.stat()),'Export mount changed')
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        for old in bound.iterdir():
            if re.fullmatch(r'[0-9a-f]{32}-[0-9a-f]{64}\.json',old.name):
                ledger.validate(old)
        for record in ledger.records():
            digest=hashlib.sha256(ledger.encode(record)).hexdigest()
            data=ledger.encode(dict(record=record,digest=digest))
            path=bound/(record['id']+'-'+digest+'.json')
            if os.path.lexists(path):
                ledger.validate(path)
                require(path.read_bytes()==data,'Export snapshot mismatch')
                continue
            with tempfile.NamedTemporaryFile(dir=bound,delete=False) as out:
                temp=Path(out.name)
                try:
                    out.write(data)
                    out.flush()
                    os.fsync(out.fileno())
                    os.link(temp,path)
                finally:
                    temp.unlink(missing_ok=True)
            os.fsync(fd)
            ledger.validate(path)
            require(path.read_bytes()==data,'Export verification failed')


def main():
    parser=argparse.ArgumentParser(description='Disk Replace Wizard · server add-on')
    parser.add_argument('action',choices=['check','enable','disable','status','render','init-state','read-only','detach-ui',
                        'package-configure','package-detach','package-restore','apt-detach','apt-restore','export','restore-integration'])
    parser.add_argument('--lab-writes',action='store_true',help='Disposable test node only. Resets on reboot.')
    args=parser.parse_args()
    action=args.action
    require(not args.lab_writes or action=='enable','Use enable --lab-writes')
    require(os.geteuid()==0,'root required')
    os.umask(0o022)
    if action.startswith(('package-','apt-')):
        package(action)
        return
    if action=='restore-integration':
        restore_integration()
        return
    if action=='export':
        export_records()
        return
    if action=='init-state':
        ledger.initialize()
        return
    if action=='render':
        render()
        return
    if action=='check':
        ledger.check_root()
        probe()
        if not any(installed(n) for n in SERVICES):
            for name in SERVICES:
                service_flags(name)
    elif action=='status':
        print('Lab writes enabled' if ledger.lab_enabled(STATE) else 'Read-only')
        pending=ledger.active()
        if pending:
            print(pending['id'],pending['phase'],pending['snapshot']['fixed']['topology']['pool'])
        if list(STATE.glob('*.boot')):
            print('Legacy ESP pending')
        present=[n for n in SERVICES if installed(n)]
        if present:
            require(len(present)==2,'Incomplete configuration')
            live_check()
            print('Disk Replace Wizard · configuration and UI overlay verified')
        else:
            print('Disk Replace Wizard · disabled')
    else:
        with maintenance(recovery=action=='enable',emergency=action in ('detach-ui','read-only')):
            marker=STATE/'lab-writes'
            marker.unlink(missing_ok=True)
            invalidate()
            if action=='enable':
                disabled()
                enable()
                set_disabled(False)
                if args.lab_writes:
                    ledger.atomic(marker,b'v1.1.0-beta\n')
                    print('Lab writes enabled until reboot. Disposable media only.')
            elif action in ('disable','detach-ui'):
                set_disabled(True)
                disable()
    print(action+' OK')


if __name__=='__main__':
    try:
        main()
    except Exception as exc:
        print('Disk Replace Wizard · STOP · '+str(exc),file=sys.stderr)
        sys.exit(1)
