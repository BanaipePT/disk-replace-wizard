"""Audit regressions. Temporary journals, synthetic drives, no host mutations."""
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import test_core as fixtures
from test_core import A,B,C,OLD,z,i
from test_recovery import confirmation

ROOT=Path(__file__).resolve().parents[1]
real_writer=z.writer_command
real_initrd=z.verify_initramfs


class Audit(unittest.TestCase):
    def setUp(self):
        w=self.w=fixtures.Wizard()
        self.addCleanup(w.doCleanups)
        w.setUp()

    def finish(self):
        self.w.boot_web()
        self.w.web('boot',**self.w.action)
        return next(z.ledger.records())

    def test_attestation_after_other_pool(self):
        w=self.w
        original=self.finish()
        other=z.ledger.start(dict(fixed=dict(profile='data',node=z.NODE,topology=dict(pool='elsewhere'))))
        z.ledger.advance(other,'CANCELLED')
        w.boot_id='new'
        state=w.web('status')
        w.web('attest',**confirmation(dict(state,proof=state['attestation'])))
        self.assertEqual(z.ledger.read(original['id'])['phase'],'COMPLETE')
        self.assertEqual(z.ledger.read(other['id']),other)
        self.assertEqual(len(w.writes),4)

    def test_history_does_not_imply_online(self):
        self.finish()
        self.w.s=self.w.s.replace('ONLINE','FAULTED')
        state=self.w.web('status')
        self.assertTrue(state['historical'])
        self.assertIn('FAULTED',state['status'])
        self.assertFalse(state['ready'])
        self.assertIn('WWN',state['protected'][0])

    def test_no_write_before_healthy_binding(self):
        w=self.w
        w.arm_web()
        w.links[A+'-part3']='/dev/sda2'
        with self.assertRaises(z.Stop): w.web('apply',**w.intent)
        self.assertFalse(w.writes)

    def test_failed_drive_disappears_after_replace(self):
        w=self.w
        old=OLD.removesuffix('-part3')
        failed=fixtures.disk('sdd','DEMOOLD0001','0xaabbccddee')
        w.devices.append(failed)
        w.links[old]='/dev/sdd'
        w.boot_web()
        del w.links[old]
        w.devices.remove(failed)
        w.boot_id='new'
        self.assertTrue(w.web('status')['ready'])
        w.links[old]='/dev/sdc'
        self.assertFalse(w.web('status')['ready'])

    def test_review_after_restart_no_replay(self):
        w=self.w
        w.ready()
        def stop(*args):
            if args[0]=='sgdisk' and args[1].startswith('--load-backup='):
                raise OSError('lost')
        w.hook=stop
        with self.assertRaises(OSError): w.apply()
        self.assertNotIn('adminProof',w.web('status'))
        w.boot_id='new'
        state=w.web('status')
        self.assertEqual(state['adminAction'],'close')
        req=confirmation(dict(state,proof=state['adminProof']))
        with self.assertRaises(z.Stop): w.web('boot',**req)
        w.web('close',**req)
        self.assertEqual(w.web('status')['phase'],'CLOSED_AFTER_REVIEW')
        self.assertIsNone(z.ledger.active())
        with self.assertRaises(z.Stop): w.web('close',**req)
        self.assertEqual(len(w.writes),1)

    def test_renew_confirmation_after_kernel_update(self):
        w=self.w
        r=self.finish()
        w.boot=w.boot.replace('versions: test','versions: new')
        for files in (w.files,w.peer_files):
            for prefix in ('vmlinuz-','initrd.img-'):
                name=prefix+'new'
                files['/'+name]=name.encode()
                (z.BOOT_DIR/name).write_bytes(name.encode())
            files['/grub/grub.cfg']=files['/grub/grub.cfg'].replace(b'-test',b'-new')
        state=w.web('status')
        self.assertEqual(state['adminAction'],'renew')
        w.web('renew',**confirmation(dict(state,proof=state['adminProof'])))
        self.assertNotIn('attestation',w.web('status'))
        self.assertEqual(z.ledger.read(r['id'])['facts']['renewals'][0]['evidence'],r['facts']['evidence'])
        w.boot_id='new'
        state=w.web('status')
        self.assertEqual(state['action'],'attest')
        w.web('attest',**confirmation(dict(state,proof=state['attestation'])))
        self.assertEqual(len(w.writes),4)

    def test_larger_target(self):
        w=self.w
        w.b['size']*=2
        w.boot_web()
        self.assertIn('--move-second-header',w.writes[0])

    def test_corrupted_source_before_writes(self):
        w=self.w
        w.ready()
        def command(*a,**kw):
            if a==('sgdisk','--verify',A):return 'CRC mismatch\nNo problems found.'
            return w.command(*a,**kw)
        z.run.side_effect=command
        with self.assertRaises(z.Stop): w.apply()
        self.assertFalse(w.writes)

    def test_duplicate_esp_partuuid(self):
        w=self.w
        w.c['children']=[dict(w.a['children'][1],uuid='EEEE-1234',kname='sdc2')]
        with self.assertRaises(z.Stop): w.ready()
        self.assertFalse(w.writes)

    def test_writer_bound_to_exact_device(self):
        w=self.w
        w.b['maj:min']='8:16'
        p=z.inspect('rpool',OLD,B)
        r=z.ledger.start(p)
        z.ledger.advance(r,'GPT_WRITING')
        args=real_writer(r,('sgdisk','--load-backup=x',B))
        self.assertIn('--property=DeviceAllow=/dev/block/8:16 rw',args)
        self.assertIn('--property=DevicePolicy=strict',args)
        self.assertNotIn('--property=DeviceAllow=block-* rw',args)
        with patch('subprocess.run') as cmd:
            cmd.return_value.stdout='active'
            with self.assertRaises(z.ledger.JournalError): z.ledger.writer_idle(r)
        self.assertFalse(w.writes)

    def test_writer_rejects_redirect(self):
        r=z.ledger.start(z.inspect('rpool',OLD,B))
        z.ledger.advance(r,'GPT_WRITING')
        with self.assertRaises(z.Stop): real_writer(r,('sgdisk','--load-backup=x',C))
        self.assertNotIn('unit',r['events'][-1])

    def test_kernel_filter_required(self):
        with self.assertRaises(RuntimeError): z.writer_guard.enforce()

    def test_boot_paths_not_duplicated(self):
        w=self.w
        for files in (w.peer_files,w.files):
            del files['/vmlinuz-test'],files['/initrd.img-test']
            files['/grub/grub.cfg']=files['/grub/grub.cfg'].replace(b' /',b' /EFI/proxmox/test/')
        self.assertEqual(self.finish()['phase'],'BOOT_VERIFIED')

    def test_bad_grub_source(self):
        w=self.w
        name='/grub/grub.cfg'
        w.peer_files[name]=w.peer_files[name].replace(b' linux',b' set root=(hd7,gpt2)\n linux')
        with self.assertRaises(z.Stop): w.boot_web()
        self.assertFalse(w.writes)

    def test_initramfs_must_have_version_matched_zfs(self):
        files=['init','usr/sbin/zpool','scripts/zfs','usr/lib/modules/6.1/zfs.ko.zst']
        with patch.object(z,'run',return_value='\n'.join(files)):
            real_initrd('6.1')
            with self.assertRaises(z.Stop): real_initrd('6.2')

    def test_part1_data_layout(self):
        w=self.w
        w.root='other/ROOT/pve'
        w.links[A+'-part1']='/dev/sda1'
        w.a['children']=[dict(w.a['children'][2],kname='sda1')]
        t=dict(pool='data',peers=[dict(path=A+'-part1')],old=dict(path=OLD[:-1]+'1'))
        self.assertEqual(z.source_profile(t,[w.a])[0],'data')
        w.a['children'][0]['fstype']='ext4'
        with self.assertRaises(z.Stop): z.source_profile(t,[w.a])

    def test_recover_empty_directory_only(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(z.ledger,'ROOT',Path(tmp)):
            z.ledger.initialize()
            z.ledger.check_root()
            (Path(tmp)/'schema').unlink()
            (Path(tmp)/'other').touch()
            with self.assertRaises(OSError): z.ledger.initialize()

    def test_efi_geometry(self):
        info='BootOrder: 0001\nBoot0001* GRUB HD(2,GPT,aaaa-bbbb,0x800,0x100)/File(\\EFI\\x.efi)'
        z.boot_safety.nvram(info,'aaaa-bbbb',['/EFI/x.efi'],z.check,False,(2,2048,256))
        with self.assertRaises(z.Stop):
            z.boot_safety.nvram(info,'aaaa-bbbb',['/EFI/x.efi'],z.check,False,(2,2000,256))

    def test_sources_checksum(self):
        digest=hashlib.sha256((ROOT/'packaging/disk-replace-wizard.sources').read_bytes()).hexdigest()
        for name in ('README.md','GUIDE.pt-PT.md'):
            self.assertIn(digest,(ROOT/name).read_text())


class Integration(unittest.TestCase):
    def setUp(self):
        w=self.w=fixtures.Installer()
        self.addCleanup(w.doCleanups)
        w.setUp()
        self.addCleanup(w.tearDown)
        marker=patch.object(i,'DISABLED',i.ROOT.parent/'disabled')
        marker.start()
        self.addCleanup(marker.stop)

    def test_old_apt_hook_signal(self):
        i.package('package-configure')
        i.disable()
        old=i.STATE/'apt-detached'
        i.ledger.atomic(old,b'1')
        i.package('package-configure')
        self.assertTrue(old.exists())
        self.assertFalse(any(i.installed(n) for n in i.SERVICES))
        i.package('apt-restore')
        self.assertFalse(old.exists())
        self.assertFalse((i.maintenance_root()/'apt-detached').exists())
        self.assertTrue(all(i.installed(n) for n in i.SERVICES))

    def test_reboot_recovers_in_read_only(self):
        i.package('package-configure')
        i.package('apt-detach')
        self.assertEqual(list(i.ledger.records()),[])
        with patch.object(i,'run',return_value='install ok unpacked'),self.assertRaises(RuntimeError):
            i.restore_integration()
        self.assertFalse(any(i.installed(n) for n in i.SERVICES))
        with patch.object(i,'run',return_value='install ok installed'):
            i.restore_integration()
        self.assertTrue(all(i.installed(n) for n in i.SERVICES))
        self.assertFalse(i.ledger.lab_enabled(i.STATE))

    def test_registration_receipt_requires_same_invocation(self):
        i.render()
        i.STATE.mkdir(exist_ok=True,mode=0o700)
        (i.STATE/('route-pvedaemon-'+'b'*32)).write_bytes(b'diskreplacewizard\n')
        with patch.object(i,'run',side_effect=['123','a'*32]),self.assertRaises(FileNotFoundError):
            self.w.original_check()

    def test_refuse_tampered_recovery_marker(self):
        path=i.maintenance_root()/'installing'
        path.symlink_to(i.JS)
        with patch.object(i,'run',return_value='install ok installed'),self.assertRaises(i.ledger.JournalError):
            i.restore_integration()
        self.w.restart.assert_not_called()
