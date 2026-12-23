"""Package, boot and recovery regression checks. No system services or devices needed."""
import errno
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

import test_core as fixtures
from test_core import A,B,C,z,i
from test_audit7 import PHASES, SAFE, REAL_RUN


class Packaging(unittest.TestCase):
    def setUp(self):
        w=self.w=fixtures.Installer()
        self.addCleanup(w.doCleanups)
        w.setUp()
        self.addCleanup(w.tearDown)
        marker=patch.object(i,'DISABLED',i.ROOT.parent/'disabled')
        marker.start()
        self.addCleanup(marker.stop)

    def test_auto_activate(self):
        i.package('package-configure')
        self.w.probe.assert_called_once()
        self.w.live_check.assert_called_once()
        self.assertTrue(all(i.installed(n) for n in i.SERVICES))
        self.assertFalse(i.ledger.lab_enabled(i.STATE))

    def test_upgrade_active_resets_plans_and_lab(self):
        i.package('package-configure')
        i.ledger.atomic(i.STATE/'lab-writes',b'v1.1.0-beta\n')
        (i.STATE/('1'*48+'.web')).touch()
        i.package('package-detach')
        self.assertFalse(any(i.installed(n) for n in i.SERVICES))
        self.assertFalse(i.ledger.lab_enabled(i.STATE))
        self.assertFalse(list(i.STATE.glob('*.web')))
        i.package('package-configure')
        self.assertTrue(all(i.installed(n) for n in i.SERVICES))
        self.assertFalse((i.STATE/'detached').exists())

    def test_disabled_persists(self):
        i.set_disabled(True)
        i.package('package-detach')
        i.package('package-configure')
        self.w.probe.assert_not_called()
        self.w.restart.assert_not_called()
        self.assertTrue(i.disabled())

    def test_invalid_marker(self):
        i.DISABLED.symlink_to(i.JS)
        with self.assertRaises(RuntimeError): i.package('package-configure')
        self.w.restart.assert_not_called()

    def test_active_record_veto_keeps_overlay(self):
        i.package('package-configure')
        record=i.ledger.start(dict(fixed=dict(profile='data',topology=dict(pool='p'))))
        i.ledger.advance(record,'REPLACE_SUBMITTING')
        with self.assertRaises(RuntimeError): i.package('package-detach')
        i.package('package-restore')
        self.assertTrue(all(i.installed(n) for n in i.SERVICES))
        self.assertEqual(i.ledger.active(),record)
        self.w.restart.assert_called_once()

    def test_recover_after_unpack_abort(self):
        i.package('package-configure')
        i.package('package-detach')
        i.package('package-restore')
        i.package('package-restore')
        self.assertTrue(all(i.installed(n) for n in i.SERVICES))
        self.assertEqual(self.w.restart.call_count,3)

    def test_incompatible_native_ui_survives(self):
        self.w.probe.side_effect=RuntimeError('unsupported PVE')
        with patch.object(i,'run',return_value='active'):
            i.package('package-configure')
        self.assertFalse(any(i.installed(n) for n in i.SERVICES))
        self.w.restart.assert_not_called()

    def test_live_check_failure_restores_native(self):
        self.w.live_check.side_effect=RuntimeError('proxy view missing')
        with patch.object(i,'run',return_value='active'):
            i.package('package-configure')
        self.assertFalse(any(i.installed(n) for n in i.SERVICES))
        self.assertEqual(self.w.restart.call_count,2)

    def test_vendor_service_failure_is_fatal(self):
        self.w.live_check.side_effect=RuntimeError('missing')
        with patch.object(i,'run',return_value='failed'),self.assertRaises(RuntimeError):
            i.package('package-configure')

    def test_busy_lock_veto(self):
        with i.maintenance(),self.assertRaises(BlockingIOError):
            i.package('package-detach')
        self.w.restart.assert_not_called()

    def test_no_export_to_root_fs(self):
        with patch.object(i,'EXPORT',i.ROOT.parent),self.assertRaises(RuntimeError):
            i.export_records()

    def test_private_export(self):
        with tempfile.TemporaryDirectory(dir='/dev/shm') as tmp, \
             patch.object(i,'EXPORT',Path(tmp)),patch.object(Path,'is_mount',return_value=True):
            self.assertNotEqual(i.EXPORT.stat().st_dev,i.ledger.ROOT.stat().st_dev)
            r=i.ledger.start(dict(fixed=dict(profile='data',topology=dict(pool='p')),proof='NO_EXPORT',token='NO_EXPORT'))
            i.export_records()
            i.export_records()
            self.assertEqual(len(list(i.EXPORT.iterdir())),1)
            path=next(i.EXPORT.iterdir())
            self.assertEqual(path.stat().st_mode & 0o777,0o600)
            self.assertNotIn('NO_EXPORT',path.read_text())
            self.assertEqual(json.loads(path.read_bytes())['record'],r)
            i.ledger.advance(r,'CANCELLED')
            i.export_records()
            self.assertEqual(len(list(i.EXPORT.iterdir())),2)
            path.chmod(0o644)
            with self.assertRaises(i.ledger.JournalError): i.export_records()

    def test_export_rejects_symlink(self):
        link=i.ROOT.parent/'link'
        link.symlink_to(i.ledger.ROOT)
        with patch.object(i,'EXPORT',link),self.assertRaises(RuntimeError): i.export_records()


class Storage(unittest.TestCase):
    def setUp(self):
        self.w=w=fixtures.Wizard()
        self.addCleanup(w.doCleanups)
        w.setUp()
        w.replace(z,'WORKER','')

    def flow(self):
        self.w.boot_web()
        self.w.web('boot',**self.w.action)

    def test_pid_reparented(self):
        with patch.object(z,'process_identity',side_effect=[(1,111),(1,112)]):
            self.assertIsNone(z.io_counters(os.getpid()))

    def test_real_descriptor_exhaustion_in_isolated_process(self):
        # Only limit the disposable helper process, never the CI runner.
        import subprocess,sys
        script="""
import replacement as z,resource,sys
z.writer_command=lambda r,args:args
resource.setrlimit(resource.RLIMIT_NOFILE,(5,5))
try:
    z.run(sys.executable,'-c','pass',write=True,watch=('c'*32,1,None))
except z.NotLaunched as exc:
    assert exc.__cause__.errno==z.errno.EMFILE
else:
    raise AssertionError('Expected launch refusal')
"""
        subprocess.run([sys.executable,'-B','-c',script],cwd=Path(z.__file__).parent,check=True)


def launch(index,number,when):
    def trial(self):
        w=self.w
        def command(*a,write=False,watch=None):
            if write and len(w.writes)==index:
                return REAL_RUN(*a,write=True,watch=watch)
            return w.command(*a,write=write,watch=watch)
        z.run.side_effect=command
        error=OSError(number,'descriptor limit')
        before=when=='before'
        with patch.object(z.subprocess,'Popen',side_effect=[error if before else Mock(pid=1234)]) as create, \
             patch.object(z,'monitor_process',side_effect=error), \
             self.assertRaises(z.NotLaunched if before else OSError):
            self.flow()
        create.assert_called_once()
        rec=next(z.ledger.records())
        self.assertEqual(rec['phase'],SAFE[index] if before else PHASES[index])
        last=rec['events'][-1]
        self.assertEqual(last['reason'] if before else last['execution'],'NOT_STARTED' if before else 'UNKNOWN')
        for _ in range(2): w.web('status')
        self.assertEqual(len(w.writes),index)
    return trial


def bad_loader(name,offset):
    def trial(self):
        w=self.w
        z.firmware.return_value=('UEFI',True)
        w.boot=fixtures.REPORT.replace('legacy bios','uefi')
        path='/EFI/proxmox/'+name+'x64.efi'
        broken=bytearray(w.files[path])
        if offset is None:
            broken=broken[:-1]
        else:
            broken[offset]^=0xff
        w.files[path]=bytes(broken)
        if offset!=600:
            # Even identical malformed copies must fail structural validation.
            w.peer_files[path]=bytes(broken)
        with self.assertRaises(z.Stop): self.flow()
        if offset==600:
            self.assertEqual(w.web('status')['phase'],'BOOT_INITIALIZING')
            self.assertEqual(len(w.writes),4)
        else:
            self.assertEqual(w.writes,[])
            self.assertIsNone(z.ledger.active())
    return trial


def interrupt(index):
    def trial(self):
        w=self.w
        drives={key:z.BASE/str(i) for i,key in enumerate((A,B,C))}
        for key,path in drives.items():
            path.write_bytes((key.encode()*4096)[:65536])
        def hashes():
            return {key:hashlib.sha256(path.read_bytes()).digest() for key,path in drives.items()}
        before=hashes()
        writes=[]
        def command(*args,write=False,watch=None):
            if write:
                target=args[2] if args[0]=='proxmox-boot-tool' else args[-1]
                device=target.split('-part')[0]
                writes.append(target)
                with drives[device].open('ab') as out:
                    out.write(args[0].encode())
                if len(writes)==index+1:
                    raise OSError(errno.EIO,'lost response')
            return w.command(*args,write=write,watch=watch)
        z.run.side_effect=command
        with self.assertRaises(OSError): self.flow()
        w.boot_id='reboot'
        w.seq='999'
        for _ in range(3): w.web('status')
        self.assertEqual(writes,[B,B+'-part3',B+'-part2',B+'-part2'][:index+1])
        after=hashes()
        for key in (A,C): self.assertEqual(before[key],after[key])
        self.assertNotEqual(before[B],after[B])
    return trial


for index,phase in enumerate(PHASES):
    setattr(Storage,'test_changed_only_selected_target_'+phase,interrupt(index))
    for code in (errno.EMFILE,errno.ENFILE):
        for when in ('before','after'):
            setattr(Storage,'test_'+errno.errorcode[code]+'_'+when+'_'+phase,launch(index,code,when))

for name in ('grub','shim'):
    for fault,offset in [('cpu',68),('section',345),('entry',105),('pe',88),('bytes',600),('short',None)]:
        setattr(Storage,'test_'+name+'_'+fault,bad_loader(name,offset))
