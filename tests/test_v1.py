"""Release gates for the pre-production review. No access to real disks."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch,Mock
import test_core as fixtures
from test_core import A,B,C,OLD,z
from test_recovery import confirmation

bs=z.boot_safety


class BootEvidence(unittest.TestCase):
    def setUp(self):
        w=self.w=fixtures.Wizard()
        self.addCleanup(w.doCleanups)
        w.setUp()

    def finish(self):
        w=self.w
        w.boot_web()
        w.web('boot',**w.action)
        state=w.web('status')
        self.assertEqual(state['phase'],'BOOT_VERIFIED')
        self.assertEqual(state['independent'],'PENDING')
        self.assertNotIn('attestation',state)
        return state

    def test_bad_default_even_with_second_valid_entry(self):
        w=self.w
        w.boot_web()
        path='/grub/grub.cfg'
        w.files[path]=b'set default=0\nmenuentry "missing" {\n linux /absent\n initrd /absent.img\n}\n'+w.files[path]
        with self.assertRaises(z.Stop): w.web('boot',**w.action)
        self.assertEqual(w.web('status')['phase'],'BOOT_INITIALIZING')
        self.assertEqual(len(w.writes),4)

    def test_bad_peer_before_first_write(self):
        del self.w.peer_files['/vmlinuz-test']
        with self.assertRaises(z.Stop): self.w.boot_web()
        self.assertEqual(self.w.writes,[])

    def test_bad_peer_after_refresh(self):
        w=self.w
        w.boot_web()
        def hook(*a):
            if a[:2]==('proxmox-boot-tool','init'):
                w.peer_files['/initrd.img-test']=b'wrong'
        w.hook=hook
        with self.assertRaises(z.Stop): w.web('boot',**w.action)
        self.assertFalse(w.web('status')['ready'])
        self.assertEqual(z.ledger.active()['phase'],'BOOT_INITIALIZING')
        self.assertEqual(len(w.writes),4)

    def test_healthy_binary_drift_even_if_both_esps_now_match(self):
        w=self.w
        z.firmware.return_value=('UEFI',False)
        w.boot=fixtures.REPORT.replace('legacy bios','uefi')
        w.boot_web()
        def hook(*a):
            if a[:2]==('proxmox-boot-tool','init'):
                path='/EFI/proxmox/grubx64.efi'
                w.files[path]=w.peer_files[path]=w.files[path]+b'changed'
        w.hook=hook
        with self.assertRaisesRegex(z.Stop,'sincronização'): w.web('boot',**w.action)
        self.assertTrue(w.web('status')['pending'])

    def test_failed_signature_prevents_gpt(self):
        z.firmware.return_value=('UEFI',True)
        self.w.boot=fixtures.REPORT.replace('legacy bios','uefi')
        bs.signed.side_effect=z.Stop('unsigned')
        with self.assertRaises(z.Stop): self.w.boot_web()
        self.assertEqual(self.w.writes,[])

    def test_missing_bios_evidence_after_init(self):
        w=self.w
        w.boot_web()
        def platform(f,cfg,paths,current=False):
            if len(paths)>1:raise z.Stop('EF02 absent')
            return {u:'fixture' for u in paths}
        z.platform_evidence.side_effect=platform
        with self.assertRaises(z.Stop): w.web('boot',**w.action)
        self.assertEqual(w.web('status')['phase'],'BOOT_INITIALIZING')

    def test_same_name_new_pool_no_history(self):
        self.finish()
        self.w.poolguid='999999'
        self.assertNotIn('phase',self.w.web('status'))

    def test_attestation_only_after_reboot_and_no_replay(self):
        w=self.w
        self.finish()
        w.boot_id='reboot'
        state=w.web('status')
        self.assertEqual(state['action'],'attest')
        params=confirmation(dict(state,proof=state['attestation']))
        with self.assertRaises(z.Stop): w.web('attest',**dict(params,target='other'))
        with self.assertRaises(z.Stop): w.web('attest',**params)
        state=w.web('status')
        params=confirmation(dict(state,proof=state['attestation']))
        with self.assertRaises(z.Stop): w.web('boot',**params)
        w.web('attest',**params)
        with self.assertRaises(z.Stop): w.web('attest',**params)
        self.assertEqual(w.web('status')['phase'],'COMPLETE')
        self.assertEqual(w.web('status')['independent'],'OPERATOR_CONFIRMED')
        self.assertEqual(len(w.writes),4)

    def test_attestation_refuses_change_after_prompt(self):
        w=self.w
        self.finish()
        w.boot_id='new'
        state=w.web('status')
        params=confirmation(dict(state,proof=state['attestation']))
        w.b['serial']='other'
        with self.assertRaises(z.Stop): w.web('attest',**params)
        self.assertNotIn('attestation',w.web('status'))
        self.assertEqual(len(w.writes),4)

    def test_invalid_completion_even_with_valid_checksum(self):
        self.finish()
        r=next(z.ledger.records())
        r['events'][-1]['phase']=r['phase']='COMPLETE'
        with self.assertRaises(z.ledger.JournalError): z.ledger._persist(r,r)
        self.assertEqual(self.w.web('status')['phase'],'NEEDS_REVIEW')

    def test_exit_error_only_explicit_verified_recovery(self):
        w=self.w
        w.boot_web()
        def command(*args,write=False,watch=None):
            if args[:2]==('proxmox-boot-tool','init'):
                r=watch[2]
                z.ledger.process(r,'STARTED',345)
                w.command(*args,write=True)
                z.ledger.process(r,'EXITED',345,3)
                raise z.Stop('simulated exit')
            return w.command(*args,write=write,watch=watch)
        z.run.side_effect=command
        with self.assertRaises(z.Stop): w.web('boot',**w.action)
        state=w.web('status')
        self.assertFalse(state['ready'])
        self.assertNotIn('proof',state)
        params=confirmation(dict(state,proof=state['reviewProof']))
        name='/vmlinuz-test'
        original=w.files.pop(name)
        with self.assertRaises(z.Stop): w.web('recheck',**params)
        w.files[name]=original
        with self.assertRaises(z.Stop): w.web('recheck',**params)
        state=w.web('status')
        w.web('recheck',**confirmation(dict(state,proof=state['reviewProof'])))
        self.assertEqual(w.web('status')['phase'],'BOOT_VERIFIED')
        self.assertEqual(len(w.writes),4)

    def test_missing_healthy_partition_blocks_first_write(self):
        self.w.arm_web()
        del self.w.links[A+'-part3']
        with self.assertRaises(z.Stop): self.w.web('apply',**self.w.intent)
        self.assertEqual(self.w.writes,[])


def last_check(index):
    def trial(self):
        w=self.w
        original=z.healthy_bindings
        def moved(f):
            if len(w.writes)==index:
                w.links[A+'-part3']='/dev/sdc'
            original(f)
        with patch.object(z,'healthy_bindings',side_effect=moved),self.assertRaises(z.Stop):
            w.boot_web()
            w.web('boot',**w.action)
        self.assertEqual(len(w.writes),index)
    return trial


for i,stage in enumerate(('gpt','replace','format','init')):
    setattr(BootEvidence,'test_last_check_'+stage,last_check(i))


def sibling(fault):
    def trial(self):
        w=self.w
        w.root='other/ROOT/pve'
        w.s=w.s.replace(OLD,OLD[:-6]).replace(A+'-part3',A)
        w.a['children']=[]
        D=z.PREFIX+'ata-TEST_ALSO_000222'
        w.devices.append(fixtures.disk('sdd','000222','0x5678'))
        w.links[D]='/dev/sdd'
        w.s=w.s.replace('\nerrors:',f'          mirror-1 ONLINE 0 0 0\n            {C} ONLINE 0 0 0\n            {D} ONLINE 0 0 0\n\nerrors:')
        def cmd(*a,**kw):
            out=w.command(*a,**kw)
            if a[:3]==('zpool','status','-g'):
                return out.replace('mirror-1','444').replace(C,'555').replace(D,'666')
            return out
        z.run.side_effect=cmd
        p=z.inspect('rpool',OLD[:-6],B)
        z.execute(p,'123')
        w.s=w.s.replace(OLD[:-6],B).replace('REMOVED','ONLINE').replace('DEGRADED','ONLINE')
        if fault=='remap': w.links[C]='/dev/sdd'
        if fault=='missing': del w.links[C]
        if fault=='identity': w.c['wwn']='0x9999'
        self.assertEqual(z.review('rpool')['phase'],'COMPLETE' if fault=='none' else 'REPLACE_SUBMITTING')
        self.assertEqual(len(w.writes),1)
    return trial

for key in ('remap','missing','identity','none'):
    setattr(BootEvidence,'test_sibling_'+key,sibling(key))


class Platform(unittest.TestCase):
    def test_boot_order_active_partuuid_and_current(self):
        info='BootOrder: 0001,0002\nBootCurrent: 0002\nBoot0002* Linux HD(2,GPT,aaaa-bbbb,0x800,0x100)/File(\\EFI\\proxmox\\shimx64.efi)'
        def run(report):
            return bs.nvram(report,'aaaa-bbbb',['/EFI/proxmox/shimx64.efi'],z.check,True)
        self.assertEqual(run(info)[0],['0002'])
        for a,b in [('0002*','0002 '),('aaaa','bbbb'),('0001,0002','0001'),('BootCurrent: 0002','BootCurrent: 0001'),('shim','other')]:
            with self.subTest(a=a),self.assertRaises(z.Stop): run(info.replace(a,b))

    def test_mbr_and_ef02(self):
        with tempfile.TemporaryDirectory() as d:
            m,p=Path(d)/'m',Path(d)/'p'
            m.write_bytes(bytes(512))
            p.write_bytes(bytes(4096))
            with self.assertRaises(z.Stop): bs.bios(m,p,z.check)
            m.write_bytes(b'GRUB'+bytes(506)+b'\x55\xaa')
            with self.assertRaises(z.Stop): bs.bios(m,p,z.check)
            p.write_bytes(bytes(range(256))*16)
            with self.assertRaises(z.Stop): bs.bios(m,p,z.check)
            mbr=bytearray(bytes(range(256))*2)
            mbr[:5]=b'\xebGRUB'
            mbr[92:100]=(2048).to_bytes(8,'little')
            mbr[-2:]=b'\x55\xaa'
            m.write_bytes(mbr)
            self.assertTrue(bs.bios(m,p,z.check,2048))
            with self.assertRaises(z.Stop): bs.bios(m,p,z.check,34)

    def test_systemd_default(self):
        entries={'proxmox-6.conf','proxmox-7.conf'}
        self.assertTrue(bs.systemd_default('default proxmox-*',entries,entries))
        for value in ('missing.conf','@saved','x\ndefault proxmox-*'):
            self.assertFalse(bs.systemd_default('default '+value,entries,entries))
        self.assertFalse(bs.systemd_default('',entries|{'other.conf'},entries))

    def test_ambiguous_grub(self):
        cfg='menuentry "PVE" {\n linux /kernel\n initrd /initrd\n}\n'
        for directive in ('set default=1','set default="${saved_entry}"','load_env','set default=0\nset default=1'):
            self.assertFalse(bs.grub_default(directive+'\n'+cfg,lambda e: True))

    def test_missing_trust_does_not_call_verifier(self):
        run=Mock()
        with tempfile.TemporaryDirectory() as d,patch.object(bs,'TRUST',Path(d)/'missing'):
            with self.assertRaises((OSError,z.Stop)): bs.signed(run,z.check,'kernel',b'unsigned')
        run.assert_not_called()


class NegativeSelection(unittest.TestCase):
    def setUp(self):
        w=self.w=fixtures.Wizard()
        self.addCleanup(w.doCleanups)
        w.setUp()
        w.arm_web()

    def refuse(self):
        with self.assertRaises(z.Stop): self.w.web('apply',**self.w.intent)
        self.assertEqual(self.w.writes,[])

    def test_duplicate_serial_after_approval(self):
        self.w.c['serial']=self.w.b['serial'].lower()
        self.refuse()

    def test_duplicate_wwn_after_approval(self):
        self.w.c['wwn']=self.w.b['wwn'].upper()
        self.refuse()

    def test_new_gpt_after_approval(self):
        self.w.b.update(pttype='gpt',ptuuid='detected-after-confirmation')
        self.refuse()

    def test_gone_after_approval(self):
        self.w.devices.remove(self.w.b)
        self.refuse()
