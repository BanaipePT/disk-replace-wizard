import os
import sys
import json
import io
import unittest
from unittest.mock import patch, Mock
from pathlib import Path
import tempfile
import contextlib
import copy
import gzip

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import replacement as z
import install as i

A=z.PREFIX+'ata-DEMO_SSD_A_DEMOGOOD002'
B=z.PREFIX+'ata-DEMO_SSD_B_DEMONEW0003'
OLD=z.PREFIX+'ata-DEMO_SSD_A_DEMOOLD0001-part3'
C=z.PREFIX+'ata-TEST_OTHER_000111'
REPORT='System currently booted with legacy bios\nWARN: old missing\nCAFE-0101 is configured with: grub (versions: test)'
G='10000000000000000001'
SIZE=512*2**30


def status():
    return Path(__file__).with_name('mirror-status.txt').read_text()


def disk(name,serial,wwn):
    return {'kname':name,'type':'disk','wwn':wwn,'model':'SSD','serial':serial,'size':SIZE,
            'maj:min':str(ord(name[-1])),'log-sec':512,'phy-sec':4096,'mountpoints':[None],
            'ro':False,'rm':False,'pttype':'gpt','fstype':None,'children':[]}


def part(name,n,start,size,kind,fs=None,uuid=None):
    return dict(kname=name+str(n),type='part',size=size,start=start,parttype=kind,partuuid='uuid'+name+str(n),
                fstype=fs,uuid=uuid,mountpoints=[None],ro=False,rm=False)


def layout(name):
    return [part(name,1,34,1007*1024,'21686148'),part(name,2,2048,2**30,'c12a7328','vfat' if name=='sda' else None,
            'CAFE-0101' if name=='sda' else None),part(name,3,2099200,510*2**30,'6a898cc3','zfs_member' if name=='sda' else None)]


class Wizard(unittest.TestCase):
    def setUp(self):
        def replace(obj,field,*a,**kw):
            m=patch.object(obj,field,*a,**kw)
            self.addCleanup(m.stop)
            return m.start()
        self.replace=replace
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        replace(z,'BASE',Path(self.tmp.name))
        durable=tempfile.TemporaryDirectory()
        self.addCleanup(durable.cleanup)
        replace(z.ledger,'ROOT',Path(durable.name)/'state')
        z.ledger.initialize()
        self.real_lab=z.ledger.lab_enabled
        replace(z.ledger,'lab_enabled',return_value=True)
        replace(z,'template_guard')
        replace(z,'verify_initramfs')
        replace(z,'writer_command',side_effect=lambda r,args:args)
        replace(z,'esp_backup',return_value=dict(esp_scope=[],esp_backups={}))
        self.real_reservation=z.reservation
        replace(z,'reservation',side_effect=lambda *a:contextlib.nullcontext())
        replace(z,'NODE','lab-01')
        replace(z,'firmware',return_value=('BIOS',None))
        replace(z,'LANG','pt')
        self.a=disk('sda','DEMOGOOD002','0x5000000000000002')
        self.a['children']=layout('sda')
        self.a['ptuuid']='original-disk'
        self.b=disk('sdb','DEMONEW0003','0x5000000000000003')
        self.b['children']=[part('sdb',n,n*100,sz,'freebsd','ufs' if n==2 else None)
                            for n,sz in enumerate([2**20,8*2**30,16*2**30,480*2**30,65536,8*2**20],1)]
        self.used=copy.deepcopy(self.b)
        self.b.update(children=[],pttype=None)
        self.boot_id='fake-boot'
        self.c=disk('sdc','000111','0x1234')
        self.devices=[self.a,self.b,self.c]
        self.links={A:'/dev/sda',A+'-part3':'/dev/sda3',B:'/dev/sdb',C:'/dev/sdc'}
        self.links.update({B+'-part'+str(j):'/dev/sdb'+str(j) for j in range(1,7)})
        self.seq='23'
        self.s=status()
        self.boot=REPORT
        self.registry='CAFE-0101\n'
        self.links['/dev/disk/by-uuid/CAFE-0101']='/dev/sda2'
        self.files={
            '/loader/loader.conf':b'default proxmox-*\n',
            '/grub/grub.cfg':b'menuentry "PVE" {\n linux /vmlinuz-test root=ZFS=rpool/ROOT/pve-1\n initrd /initrd.img-test\n}\n',
            '/loader/entries/proxmox-test.conf':b'linux /EFI/proxmox/test/vmlinuz-test\ninitrd /EFI/proxmox/test/initrd.img-test\noptions root=ZFS=rpool/ROOT/pve-1\n',
        }
        for base in ('/','/EFI/proxmox/test/'):
            for name in ('vmlinuz-test','initrd.img-test'):
                self.files[base+name]=name.encode()
                (Path(durable.name)/name).write_bytes(name.encode())
        app=bytearray(1024)
        app[:2]=b'MZ'
        app[60]=64
        app[64:70]=b'PE\x00\x00\x64\x86'
        app[88:90]=b'\x0b\x02'
        app[156]=10
        import struct
        struct.pack_into('<H',app,70,1)
        struct.pack_into('<HH',app,84,240,2)
        struct.pack_into('<I',app,104,4096)
        struct.pack_into('<I',app,148,512)
        struct.pack_into('<IIII',app,336,512,4096,512,512)
        struct.pack_into('<I',app,364,0x60000020)
        for path in ('/EFI/proxmox/grubx64.efi','/EFI/proxmox/shimx64.efi','/EFI/systemd/systemd-bootx64.efi'):
            self.files[path]=bytes(app)
        self.peer_files=self.files.copy()
        def fat_read(esp,name,limit,reference=None):
            data=(self.peer_files if esp.startswith('/dev/disk/by-uuid/') else self.files)[name]
            z.check(0<len(data)<=limit and (reference is None or data==reference.read()),'ESP divergente')
            return data
        replace(z,'platform_evidence',side_effect=lambda f,cfg,paths,current=False:{u:'fixture' for u in paths})
        replace(z.boot_safety,'signed',return_value='fixture-cert')
        replace(z,'BOOT_DIR',Path(durable.name))
        replace(z,'fat_read',side_effect=fat_read)
        self.root='rpool/ROOT/pve-1'
        self.writes=[]
        self.hook=lambda *a:None
        self.poolguid='90123'
        self.oldguid=G
        self.real_usage=z.usage
        replace(z,'ls',side_effect=lambda:copy.deepcopy(self.devices))
        replace(z,'aliases',side_effect=lambda:self.links.copy())
        real=os.path.realpath
        replace(os.path,'realpath',side_effect=lambda p,*a,**kw:self.links.get(str(p),real(p,*a,**kw)))
        orig=Path.read_text
        def read(p,*a,**kw):
            if p==z.ESP_REGISTRY: return self.registry
            if p.name=='diskseq': return self.seq
            if p.name=='boot_id': return self.boot_id
            return orig(p,*a,**kw)
        replace(Path,'read_text',read)
        replace(z,'audit')
        replace(z,'usage')
        self.direct_guard=z.guard
        replace(z,'guard')
        replace(z,'exclusive',side_effect=lambda n:contextlib.nullcontext())
        replace(z,'run',side_effect=self.command)
        replace(sys.stdin,'isatty',return_value=True)
        replace(sys,'stdout',io.StringIO())
        self.answer=replace(__import__('builtins'),'input',return_value='DEMONEW0003')

    def command(self,*a,write=False,watch=None):
        if write: self.writes.append(a)
        self.hook(*a)
        if a[:2]==('zpool','list'): return 'rpool'
        if a[:3]==('zpool','status','-P'):
            if self.writes and self.writes[-1][:2]==('zpool','replace'):
                return self.s.replace(OLD if OLD in self.s else OLD[:-6],self.writes[-1][-1])
            return self.s
        if a[:3]==('zpool','status','-g'):
            return (self.s.replace('mirror-0','777').replace(OLD,self.oldguid).replace(A+'-part3','888')
                    .replace(B+'-part3','999').replace(OLD[:-6],self.oldguid).replace(A,'888').replace(B,'999'))
        if a[:2]==('zpool','get'): return self.poolguid
        if a[0]=='fsck.fat':
            assert a[1]=='-n' and (a[2]==B+'-part2' or a[2].startswith('/dev/disk/by-uuid/'))
            return ''
        if a[0]=='mdir':
            if a[2].startswith('/dev/disk/by-uuid/'): return '\n'.join('::'+p for p in self.peer_files)
            assert a==('mdir','-i',B+'-part2','-b','-s','::/')
            return '\n'.join('::'+p for p in self.files)
        if a[0]=='pvesh': return '[]'
        if a[0]=='findmnt': return self.root
        if a[0]=='wipefs': return ''
        if a[0]=='proxmox-boot-tool':
            if a[1]=='status': return self.boot
            if a[1]=='format': self.b['children'][1].update(fstype='vfat',uuid='ABCD-1234')
            if a[1]=='format': self.links['/dev/disk/by-uuid/ABCD-1234']='/dev/sdb2'
            if a[1]=='init':
                self.registry+='ABCD-1234\n'
                self.boot+='\nABCD-1234 is configured with: '+('grub' if a[-1]=='grub' else 'uefi')+' (versions: test)'
            return ''
        if a[:2]==('sgdisk','--verify'): return 'No problems found.'
        if a[0]=='sgdisk' and write:
            self.b.update(pttype='gpt',ptuuid='fresh-disk')
            self.b['children']=layout('sdb')
        if a[0] in ('blockdev','udevadm','sgdisk') or a[:2]==('zpool','replace'): return ''
        raise AssertionError(a)

    def simulate(self):
        inv=z.inventory('rpool',OLD)
        d=next(x for x in inv['choices'] if x['path']==B)
        self.params=['rpool',OLD,B,inv['tag'],d['tag']]
        self.plan=z.plan(*self.params)
        self.token=self.plan['token']
        self.phrase=self.plan['phrase']

    def ready(self):
        self.simulate()
        self.answer.side_effect=['DEMOOLD0001','DEMONEW0003']
        z.arm(self.token)
        self.answer.side_effect=None

    def apply(self):
        z.apply(self.token,self.phrase,'DEMOOLD0001','DEMONEW0003','1')
        self.token=z.ledger.active()['id']

    def blocked(self):
        with self.assertRaises(z.Stop): self.apply()
        self.assertEqual(self.writes,[])

    def test_final_guard_device_change(self):
        guard=self.direct_guard
        d=z.identity(self.b)
        f={'destination':B,'device':d}
        self.replace(os,'stat',return_value=Mock(st_mode=0o060000,st_rdev=os.makedev(8,16)))
        with self.assertRaisesRegex(z.Stop,'Dispositivo de destino alterado'): guard(f)
        self.seq='888'
        with self.assertRaisesRegex(z.Stop,'reconectado'): guard(f)

    def test_pool_change_before_replace(self):
        self.ready()
        def hook(*args):
            if args[0]=='udevadm': self.poolguid='999999'
        self.hook=hook
        with self.assertRaises(z.Stop): self.apply()
        self.assertEqual(len(self.writes),1)

    def test_preview_cli_end_to_end(self):
        self.answer.side_effect=['1','1','1']
        z.wizard(preview=True)
        self.assertIn('DEMONEW0003',sys.stdout.getvalue())
        self.assertEqual(self.writes,[])
        self.assertEqual(list(z.BASE.iterdir()),[])

    def test_cancel_cli(self):
        self.answer.side_effect=['1','1','1','']
        z.wizard()
        self.assertEqual(self.writes,[])
        self.assertFalse(list(z.BASE.glob('*.ok')))

    def test_boot_partition_guid_change(self):
        self.ready()
        self.apply()
        self.s=self.s.replace(OLD,B+'-part3').replace('REMOVED','ONLINE').replace('DEGRADED','ONLINE')
        self.b['children'][1]['partuuid']='different'
        with self.assertRaisesRegex(z.Stop,'Partições alteradas'): z.boot(self.token)
        self.assertEqual(len(self.writes),2)

    def test_final_state_wrong_disk(self):
        self.ready()
        def hook(*a):
            if a[:2]==('zpool','replace'): self.s=self.s.replace(OLD,C)
        self.hook=hook
        with self.assertRaisesRegex(z.Stop,'Replace aceite'): self.apply()
        self.assertFalse(list(z.BASE.glob('*.boot')))

    def test_other_pool_member(self):
        self.b.update(copy.deepcopy(self.used))
        self.replace(Path,'iterdir',return_value=[])
        self.replace(Path,'is_dir',return_value=True)
        self.replace(Path,'glob',return_value=[])
        self.replace(Path,'read_text',return_value='')
        z.run.side_effect=lambda *a:'config: oldpool\n /dev/sdb4 ONLINE 0 0 0'
        with self.assertRaisesRegex(z.Stop,'Membro de uma pool'): self.real_usage(self.b,self.links)

    def test_initial_demo_six_partitions(self):
        self.b.update(copy.deepcopy(self.used))
        self.simulate()
        self.assertEqual(self.writes,[])
        self.assertIn('sdb6',self.plan['summary'])
        self.assertIn('ufs',self.plan['summary'])
        self.assertIn(G,self.phrase)

    def test_selection_not_first(self):
        self.devices.reverse()
        self.ready()
        self.apply()
        self.assertEqual(len(self.writes),2)
        self.assertEqual(self.writes[0][-1],B)
        self.assertEqual(self.writes[1],('zpool','replace','rpool',G,B+'-part3'))
        self.assertNotIn('-f',self.writes[1])
        self.assertNotIn(A,str(self.writes))
        self.assertNotIn(C,str(self.writes))

    def test_boot_after_online(self):
        self.ready()
        self.apply()
        self.s=self.s.replace(OLD,B+'-part3').replace('REMOVED','ONLINE').replace('DEGRADED','ONLINE')
        self.answer.side_effect=['DEMOOLD0001','DEMONEW0003','GRUB DEMONEW0003']
        z.boot(self.token)
        self.assertEqual(self.writes[2:],[('proxmox-boot-tool','format',B+'-part2'),
                         ('proxmox-boot-tool','init',B+'-part2','grub')])
        with self.assertRaises(z.Stop): z.boot(self.token)

    def test_no_boot_degraded(self):
        self.ready()
        self.apply()
        with self.assertRaises(z.Stop): z.boot(self.token)
        self.assertEqual(len(self.writes),2)

    def test_data_whole_disk(self):
        self.root='other/ROOT/pve'
        self.s=self.s.replace(OLD,OLD[:-6]).replace(A+'-part3',A)
        self.b.update(children=[],pttype=None)
        self.a['children']=[]
        p=z.inspect('rpool',OLD[:-6],B)
        z.execute(p,'123')
        self.assertEqual(self.writes,[('zpool','replace','rpool',G,B)])
        self.assertTrue(z.review('rpool')['pending'])
        self.s=self.s.replace(OLD[:-6],B).replace('REMOVED','ONLINE').replace('DEGRADED','ONLINE')
        self.assertEqual(z.review('rpool')['phase'],'COMPLETE')

    def test_prevent_replay(self):
        self.ready()
        original=self.token
        self.apply()
        self.token=original
        with self.assertRaises(z.Stop): self.apply()
        self.assertEqual(len(self.writes),2)

    def test_single_writer(self):
        self.ready()
        with z.lock(),self.assertRaisesRegex(z.Stop,"Outra operação"): self.apply()
        self.assertEqual(self.writes,[])

    def test_wrong_phrase(self):
        self.ready()
        self.phrase+=' '
        self.blocked()

    def test_wrong_serial(self):
        self.simulate()
        self.answer.return_value='DEMOGOOD002'
        with self.assertRaises(z.Stop): z.arm(self.token)
        self.blocked()

    def test_requires_arm(self):
        self.simulate()
        self.blocked()

    def test_timeout(self):
        self.ready()
        self.replace(z.time,'monotonic',return_value=10**14)
        self.blocked()

    def test_plan_changed(self):
        self.ready()
        path=z.BASE/self.token
        data=json.loads(path.read_text())
        data['snapshot']['fixed']['destination']=C
        path.write_text(json.dumps(data))
        self.blocked()

    def test_stale_ui(self):
        self.simulate()
        self.b['serial']='newxyz'
        with self.assertRaises(z.Stop): z.plan(*self.params)
        self.assertEqual(self.writes,[])

    def test_redirect_old_to_healthy(self):
        with self.assertRaises(z.Stop): z.inventory('rpool',A+'-part3')

    def test_target_is_source_alias(self):
        self.links[C]='/dev/sda'
        with self.assertRaises(z.Stop): z.inspect('rpool',OLD,C)

    def test_target_is_partition(self):
        with self.assertRaises(z.Stop): z.inspect('rpool',OLD,B+'-part2')

    def test_incomplete_gpt_stops(self):
        self.ready()
        def hook(*a):
            if a[0]=='blockdev': self.b['children'].pop()
        self.hook=hook
        with self.assertRaises(z.Stop): self.apply()
        self.assertEqual(len(self.writes),1)

    def test_reconnect_after_gpt(self):
        self.ready()
        def hook(*a):
            if a[0]=='blockdev': self.seq='401'
        self.hook=hook
        with self.assertRaises(z.Stop): self.apply()
        self.assertEqual(len(self.writes),1)

    def test_gpt_command_failure(self):
        self.ready()
        def hook(*a):
            if a[0]=='sgdisk' and a[-1]==B: raise z.Stop('I/O')
        self.hook=hook
        with self.assertRaises(z.Stop): self.apply()
        self.assertEqual(len(self.writes),1)

    def test_unsafe_args(self):
        for v in ['../bad','--help','$(id)','pool;abc','pool\n','/dev/sdb','']:
            with self.assertRaises(z.Stop): z.topology(v)
            with self.assertRaises(z.Stop): z.load(v)
        self.assertEqual(self.writes,[])

    def test_wrong_node(self):
        self.replace(sys,'stdin',io.StringIO('{"node":"lab-02","op":"apply"}'))
        with self.assertRaises(z.Stop): z.api()

    def test_protected_signatures(self):
        self.b.update(copy.deepcopy(self.used))
        self.replace(Path,"iterdir",return_value=[])
        for sig in ('zfs_member','LVM2_member','crypto_LUKS','linux_raid_member','ext4','ntfs','swap'):
            self.b['children'][1]['fstype']=sig
            with self.assertRaises(z.Stop): self.real_usage(self.b,self.links)

    def test_mounted(self):
        self.b['mountpoints']=['/mnt/existing']
        with self.assertRaises(z.Stop): self.real_usage(self.b,self.links)

    def test_vm_config(self):
        self.replace(Path,'iterdir',return_value=iter([]))
        self.replace(Path,'is_dir',return_value=True)
        self.replace(Path,'glob',return_value=[Path('/vm.conf')])
        self.replace(Path,'read_text',lambda p:'scsi0: '+B if p.name=='vm.conf' else '')
        with self.assertRaisesRegex(z.Stop,'vm.conf'): self.real_usage(self.b,self.links)

    def test_disallowed_signature_probe(self):
        z.run.side_effect=lambda *a:'zfs_member 0x10'
        with self.assertRaises(z.Stop): z.sigs(self.b)



    def test_incomplete_arm_target(self):
        self.simulate()
        self.answer.side_effect=['DEMOOLD0001','DEMONEW']
        with self.assertRaises(z.Stop): z.arm(self.token)
        self.blocked()

    def test_double_arm(self):
        self.ready()
        with self.assertRaises(z.Stop): z.arm(self.token)
        self.assertEqual(self.writes,[])

    def test_non_interactive_arm(self):
        self.simulate()
        sys.stdin.isatty.return_value=False
        with self.assertRaises(z.Stop): z.arm(self.token)
        self.blocked()

    def test_plan_changed_during_confirmation(self):
        self.simulate()
        def answer(prompt):
            if 'DEMOOLD0001' in prompt: return 'DEMOOLD0001'
            fp=z.BASE/self.token
            data=json.loads(fp.read_text())
            data['snapshot']['fixed']['destination']=C
            fp.write_text(json.dumps(data))
            return 'DEMONEW0003'
        self.answer.side_effect=answer
        with self.assertRaises(z.Stop): z.arm(self.token)
        self.blocked()

    def test_missing_origin_ambiguous_format_requires_guid(self):
        self.links.pop(A)
        inv=z.inventory('rpool',OLD)
        self.assertEqual(inv['origin']['kind'],'ZFS GUID')
        self.assertEqual(inv['origin']['serial'],G)
        self.assertEqual(self.writes,[])

    def test_origin_alias_now_on_different_disk(self):
        self.ready()
        self.links[OLD]='/dev/sdc'
        self.blocked()

    def test_old_serial_duplicate_on_third_disk(self):
        self.ready()
        self.c.update(serial='DEMOOLD0001')
        self.blocked()

    def test_live_origin_device(self):
        self.c.update(serial='DEMOOLD0001')
        self.links[OLD]='/dev/sdc'
        self.ready()
        self.assertEqual(z.load(self.token)['fixed']['origin']['via'],'lsblk')
        self.links.pop(OLD)
        self.blocked()

    def test_saved_origin_unverifiable_wwn(self):
        t=z.topology('rpool')
        t['old']['path']=z.PREFIX+'wwn-0x1234-part3'
        self.assertEqual(z.old_identity(t,self.devices,self.links)['serial'],G)

    def test_language_restored_by_arm(self):
        self.replace(z,'LANG','nl')
        self.simulate()
        z.language('zh_CN')
        self.answer.side_effect=['DEMOOLD0001','DEMONEW0003']
        z.arm(self.token)
        self.assertEqual(z.LANG,'nl')
        self.assertIn('Bron · vervangen',self.answer.call_args_list[0].args[0])

    def test_language_switch_api(self):
        self.ready()
        with self.assertRaises(z.Stop):
            z.apply(self.token,self.phrase,'DEMOOLD0001','DEMONEW0003','1','ja' if z.LANG!='ja' else 'nl')
        self.assertEqual(self.writes,[])

    def test_api_extra_destination_rejected(self):
        self.ready()
        msg=dict(node='lab-01',op='apply',token=self.token,confirm=self.phrase,source='DEMOOLD0001',
                 target='DEMONEW0003',ack='1',lang=z.LANG,dest=C)
        self.replace(sys,'stdin',io.StringIO(json.dumps(msg)))
        with self.assertRaises(z.Stop): z.api()
        self.assertEqual(self.writes,[])

    def test_web_cannot_use_cli_authorization(self):
        self.ready()
        msg=dict(node='lab-01',op='apply',token=self.token,confirm=self.phrase,source='DEMOOLD0001',
                 target='DEMONEW0003',ack='1',lang=z.LANG)
        self.replace(sys,'stdin',io.StringIO(json.dumps(msg)))
        with self.assertRaises(z.Stop): z.api()
        self.assertEqual(self.writes,[])

    def test_boot_mounted_esp(self):
        self.ready()
        self.apply()
        self.s=self.s.replace(OLD,B+'-part3').replace('REMOVED','ONLINE').replace('DEGRADED','ONLINE')
        self.b['children'][1]['mountpoints']=['/mnt/existing']
        with self.assertRaises(z.Stop): z.boot(self.token)
        self.assertEqual(len(self.writes),2)

    def test_boot_wrong_serial(self):
        self.ready()
        self.apply()
        self.s=self.s.replace(OLD,B+'-part3').replace('REMOVED','ONLINE').replace('DEGRADED','ONLINE')
        self.answer.return_value='GRUB DEMOGOOD002'
        with self.assertRaises(z.Stop): z.boot(self.token)
        self.assertEqual(len(self.writes),2)

    def test_boot_swap_after_format(self):
        self.ready()
        self.apply()
        self.s=self.s.replace(OLD,B+'-part3').replace('REMOVED','ONLINE').replace('DEGRADED','ONLINE')
        self.answer.side_effect=['DEMOOLD0001','DEMONEW0003','GRUB DEMONEW0003']
        def hook(*a):
            if a[0]=='udevadm': self.links[B+'-part2']='/dev/sda2'
        self.hook=hook
        with self.assertRaises(z.Stop): z.boot(self.token)
        self.assertEqual(len(self.writes),3)
        self.assertEqual(self.writes[-1][-1],B+'-part2')

    def test_internationalized_cli_end_to_end(self):
        self.replace(z,'LANG','pt_BR')
        self.answer.side_effect=['1','1','1','ZFS','DEMOOLD0001','DEMONEW0003','ZFS rpool '+G]
        z.wizard()
        self.assertEqual(self.writes[-1],('zpool','replace','rpool',G,B+'-part3'))

    def test_locale_config_overrides_system(self):
        self.replace(Path,'exists',return_value=True)
        self.replace(Path,'read_text',return_value='keyboard: pt\nlanguage: nl\n')
        self.assertEqual(z.default_locale(),'nl')

    def test_guard_invalid_plan_filename(self):
        self.ready()
        other=z.BASE/('a'*32)
        other.symlink_to(z.BASE/self.token)
        with self.assertRaises(z.Stop): z.load(other.name)

    def test_gpt_duplicate_uuid(self):
        self.ready()
        def hook(*a):
            if a[0]=='blockdev': self.b['children'][1]['partuuid']=self.a['children'][1]['partuuid']
        self.hook=hook
        with self.assertRaises(z.Stop): self.apply()
        self.assertEqual(len(self.writes),1)

    def test_unplug_while_reading_gpt(self):
        self.ready()
        def hook(*a):
            if a[0]=='sgdisk': self.links.pop(B)
        self.hook=hook
        self.blocked()


    def web(self,op,**params):
        msg={'node':'lab-01','pool':'rpool','op':op,'lang':z.LANG,**params}
        out=io.StringIO()
        with patch.object(sys,'stdin',io.StringIO(json.dumps(msg))),patch.object(sys,'stdout',out):
            z.api()
        if op not in ('apply','boot','attest','recheck','close','renew'):
            return json.loads(out.getvalue())

    def review_web(self):
        inv=self.web('inventory',leaf=OLD)
        d=next(x for x in inv['choices'] if x['path']==B)
        r=self.web('plan',leaf=OLD,dest=B,tag=inv['tag'],choice=d['tag'])
        self.intent=dict(token=r['token'],source=r['source'],target=r['target'],confirm=r['phrase'],ack='1')
        return r

    def arm_web(self):
        self.review_web()
        approved=self.web('authorize',**self.intent)
        self.intent.update(proof=approved['proof'])

    def boot_web(self):
        self.arm_web()
        self.web('apply',**self.intent)
        self.s=self.s.replace(OLD,B+'-part3').replace('REMOVED','ONLINE').replace('DEGRADED','ONLINE')
        r=self.web('status')
        self.assertTrue(r['ready'])
        self.action=dict(token=r['token'],source=r['source'],target=r['target'],confirm=r['phrase'],ack='1',proof=r['proof'])
        return r

    def test_browser_only_bios(self):
        with patch.object(sys.stdin,'isatty',return_value=False):
            r=self.boot_web()
            self.assertEqual(r['boot'],'BIOS · GRUB')
            self.web('boot',**self.action)
        self.answer.assert_not_called()
        self.assertEqual(self.writes[-1],('proxmox-boot-tool','init',B+'-part2','grub'))
        self.assertFalse(self.web('status')['pending'])

    def test_browser_only_uefi_grub_secure(self):
        z.firmware.return_value=('UEFI',True)
        self.boot=REPORT.replace('legacy bios','uefi')
        r=self.boot_web()
        self.assertIn('Secure Boot ON',r['boot'])
        self.web('boot',**self.action)
        self.assertEqual(self.writes[-1],('proxmox-boot-tool','init',B+'-part2','grub'))

    def test_browser_only_uefi_grub_no_secure(self):
        z.firmware.return_value=('UEFI',False)
        self.boot=REPORT.replace('legacy bios','uefi')
        self.boot_web()
        self.web('boot',**self.action)
        self.assertEqual(self.writes[-1][-1],'grub')

    def test_browser_only_uefi_systemd(self):
        z.firmware.return_value=('UEFI',False)
        self.boot=REPORT.replace('legacy bios','uefi').replace('grub','uefi')
        r=self.boot_web()
        self.assertIn('systemd-boot',r['boot'])
        self.web('boot',**self.action)
        self.assertEqual(self.writes[-1],('proxmox-boot-tool','init',B+'-part2'))

    def test_boot_stale_mode_after_resilver(self):
        self.boot_web()
        z.firmware.return_value=('UEFI',False)
        self.boot=REPORT.replace('legacy bios','uefi')
        with self.assertRaises(z.Stop): self.web('boot',**self.action)
        self.assertEqual(len(self.writes),2)

    def test_web_no_boot_before_online(self):
        self.arm_web()
        self.web('apply',**self.intent)
        r=self.web('status')
        self.assertTrue(r['pending'])
        self.assertFalse(r['ready'])
        self.assertNotIn('proof',r)
        self.assertEqual(len(self.writes),2)

    def test_replay_web_boot(self):
        self.boot_web()
        self.web('boot',**self.action)
        with self.assertRaises(z.Stop): self.web('boot',**self.action)
        self.assertEqual(len(self.writes),4)

    def test_source_disconnected_after_replace(self):
        self.boot_web()
        self.a['serial']='other'
        with self.assertRaises(z.Stop): self.web('boot',**self.action)
        self.assertEqual(len(self.writes),2)

    def test_web_boot_no_proof(self):
        self.boot_web()
        self.action.pop('proof')
        with self.assertRaises(z.Stop): self.web('boot',**self.action)
        self.assertEqual(len(self.writes),2)

    def test_boot_change_target_confirmation(self):
        self.boot_web()
        self.action['target']=self.a['serial']
        with self.assertRaises(z.Stop): self.web('boot',**self.action)
        self.assertEqual(len(self.writes),2)

    def test_web_no_authorization(self):
        self.review_web()
        with self.assertRaises(z.Stop): self.web('apply',**self.intent)
        with self.assertRaises(z.Stop): self.web('apply',proof='0'*48,**self.intent)
        self.assertEqual(self.writes,[])

    def test_web_auth_not_valid_after_two_minutes(self):
        self.arm_web()
        now=z.time.monotonic()
        with patch.object(z.time,'monotonic',return_value=now+121):
            with self.assertRaises(z.Stop): self.web('apply',**self.intent)
        self.assertEqual(self.writes,[])

    def test_wrong_web_token(self):
        self.arm_web()
        first=self.intent.copy()
        self.arm_web()
        self.intent['proof']=first['proof']
        with self.assertRaises(z.Stop): self.web('apply',**self.intent)
        self.assertEqual(self.writes,[])

    def test_web_after_disk_reconnect(self):
        self.arm_web()
        self.seq='555'
        with self.assertRaises(z.Stop): self.web('apply',**self.intent)
        self.assertEqual(self.writes,[])

    def test_web_bad_target_before_authorization(self):
        self.review_web()
        self.intent.update(target='XX')
        with self.assertRaises(z.Stop): self.web('authorize',**self.intent)
        self.assertFalse(list(z.BASE.glob('*.web')))
        self.assertEqual(self.writes,[])

    def test_web_bad_source_after_authorization(self):
        self.arm_web()
        self.intent.update(source=self.a['serial'])
        with self.assertRaises(z.Stop): self.web('apply',**self.intent)
        self.assertEqual(self.writes,[])

    def test_web_final_replay(self):
        self.arm_web()
        self.web('apply',**self.intent)
        with self.assertRaises(z.Stop): self.web('apply',**self.intent)
        self.assertEqual(len(self.writes),2)

    def test_serial_missing_target_wwn(self):
        self.b['serial']=None
        self.arm_web()
        self.assertEqual(self.intent['target'],self.b['wwn'])
        self.web('apply',**self.intent)
        self.assertEqual(self.writes[-1],('zpool','replace','rpool',G,B+'-part3'))

    def test_serial_missing_both(self):
        self.links.pop(A)
        self.b['serial']=None
        r=self.review_web()
        self.assertEqual((r['sourceKind'],r['targetKind']),('ZFS GUID','WWN'))
        self.assertEqual((r['source'],r['target']),(G,self.b['wwn']))
        self.intent['source']=self.a['serial']
        with self.assertRaises(z.Stop): self.web('authorize',**self.intent)

    def test_unidentified_candidate_excluded(self):
        self.b.update(serial=None,wwn=None)
        r=self.web('inventory',leaf=OLD)
        self.assertNotIn(B,[x['path'] for x in r['choices']])

    def test_info_no_writes(self):
        self.b.update(copy.deepcopy(self.used))
        inv=self.web('inventory',leaf=OLD)
        self.assertIn(G,str(inv['details']))
        d=next(x for x in inv['choices'] if x['path']==B)
        self.assertIn('/dev/sdb6',str(d['details']))
        self.assertIn('ufs',str(d['details']))
        self.assertEqual(self.writes,[])

    def test_no_serial_no_wwn_by_port(self):
        self.b.update(serial=None,wwn=None)
        port=z.PORT+'pci-0000:03:00.0-ata-4'
        for k,v in list(self.links.items()):
            if k.startswith(B): self.links[k.replace(B,port)]=v
        self.replace(sys.modules[__name__],'B',port)
        self.simulate()
        self.assertEqual(self.plan['target'],'pci-0000:03:00.0-ata-4')
        self.assertTrue(self.plan['blocked'])
        with self.assertRaises(z.Stop): z.arm(self.token)
        self.assertEqual(self.writes,[])

    def test_no_serial_port_replug(self):
        self.b.update(serial=None,wwn=None)
        port=z.PORT+'pci-0000:03:00.0-ata-4'
        self.links[port]='/dev/sdb'
        self.replace(sys.modules[__name__],'B',port)
        self.simulate()
        self.seq='90'
        with self.assertRaises(z.Stop): z.arm(self.token)
        self.assertEqual(self.writes,[])

    def test_numeric_vdev_guid_only(self):
        self.s=self.s.replace(OLD,G)
        inv=self.web('inventory',leaf=G)
        self.assertEqual(inv['origin']['kind'],'ZFS GUID')
        d=next(x for x in inv['choices'] if x['path']==B)
        r=self.web('plan',leaf=G,dest=B,tag=inv['tag'],choice=d['tag'])
        self.assertEqual(r['source'],G)

    def test_web_no_custom_loader(self):
        self.boot_web()
        with self.assertRaises(z.Stop): self.web('boot',loader='uefi',**self.action)
        self.assertEqual(len(self.writes),2)


def rejected_boot(mode,secure,report):
    def test(self):
        z.firmware.return_value=(mode,secure)
        self.boot=report
        with self.assertRaises(z.Stop): self.review_web()
        self.assertEqual(self.writes,[])
    return test


for name,inputs in {
    'sysfs_disagrees':('UEFI',False,REPORT),
    'mixed':('BIOS',None,REPORT+'\nFACE-BEEF is configured with: uefi (versions: test)'),
    'unknown_loader':('BIOS',None,REPORT.replace('grub','other')),
    'empty_versions':('BIOS',None,REPORT.replace('versions: test','versions: ')),
    'missing_peer_uuid':('BIOS',None,REPORT.replace('CAFE','AABB')),
    'duplicate_uuid':('BIOS',None,REPORT+'\nCAFE-0101 is configured with: grub (versions: test)'),
    'bios_systemd':('BIOS',None,REPORT.replace('grub','uefi')),
    'secure_systemd':('UEFI',True,REPORT.replace('legacy bios','uefi').replace('grub','uefi')),
}.items():
    setattr(Wizard,'test_bad_boot_'+name,rejected_boot(*inputs))


def localized(code):
    def test(self):
        self.replace(z,'LANG',code)
        self.simulate()
        self.assertEqual(z.locale(code),code)
        self.assertEqual(z.locale(code.replace('_','-')),code)
        self.assertEqual(set(z.TEXT[code]),set(z.TEXT['en']))
        self.assertTrue(all(v.strip() for v in z.TEXT[code].values()))
        self.assertIn(z.tr('source').upper(),self.plan['summary'])
        self.assertIn(z.tr('target').upper(),self.plan['summary'])
        self.assertIn(z.tr('erase'),self.plan['summary'])
        self.assertIn(z.tr('protected'),z.diagnostic('Dispositivo montado'))
        self.assertEqual((self.plan['source'],self.plan['target']),('DEMOOLD0001','DEMONEW0003'))
        self.assertEqual(self.writes,[])
    return test


for code in z.TEXT:
    setattr(Wizard,'test_i18n_'+code,localized(code))


def refusal(a,b,ack):
    def test(self):
        self.ready()
        with self.assertRaises(z.Stop): z.apply(self.token,self.phrase,a,b,ack)
        self.assertEqual(self.writes,[])
    return test


old_sn,new_sn='DEMOOLD0001','DEMONEW0003'
for name,values in {
    'inverted':(new_sn,old_sn,'1'),'equal':(new_sn,new_sn,'1'),'empty':('','','1'),
    'healthy':('DEMOGOOD002',new_sn,'1'),'space':(old_sn,new_sn+' ','1'),
    'case':(old_sn,new_sn.lower(),'1'),'ack':(old_sn,new_sn,'0'),
    'omitted':(None,new_sn,'1'),'prefix':(old_sn[:-1],new_sn,'1'),
    'ack_bool':(old_sn,new_sn,True),'partial':(old_sn,new_sn[-6:],'1'),
    'unicode':(old_sn,new_sn+'\u200b','1'),'healthy_target':(old_sn,'DEMOGOOD002','1'),
}.items():
    setattr(Wizard,'test_confirmation_'+name,refusal(*values))


def failure_at(prefix,writes):
    def test(self):
        self.ready()
        def hook(*a):
            if a[:len(prefix)]==prefix: raise z.Stop('I/O')
        self.hook=hook
        with self.assertRaises(z.Stop): self.apply()
        self.assertEqual(len(self.writes),writes)
        self.assertFalse(list(z.BASE.glob('*.boot')))
        with self.assertRaises(z.Stop): self.apply()
        self.assertEqual(len(self.writes),writes)
    return test


for name,prefix,count in [('probe',('wipefs',),0),('partitions',('blockdev',),1),('settle',('udevadm',),1),
                          ('replace',('zpool','replace'),2),('status',('zpool','status','-P'),0)]:
    setattr(Wizard,'test_io_failure_'+name,failure_at(prefix,count))


def mutation(fun):
    def test(self):
        self.ready()
        fun(self)
        self.blocked()
    return test


for name,fn in {
    'serial':lambda s:s.b.update(serial='OTHER'),
    'wwn':lambda s:s.b.update(wwn='0xffff'),
    'duplicate_wwn':lambda s:s.c.update(wwn=s.b['wwn']),
    'duplicate_serial':lambda s:s.c.update(serial=s.b['serial']),
    'smaller':lambda s:s.b.update(size=SIZE-512),
    'sector':lambda s:s.b.update(**{'log-sec':4096}),
    'alias':lambda s:s.links.update({B:'/dev/sdc'}),
    'missing':lambda s:s.links.pop(B),
    'diskseq':lambda s:setattr(s,'seq','99'),
    'poolguid':lambda s:setattr(s,'poolguid','4321'),
    'guid':lambda s:setattr(s,'oldguid','123456'),
    'resilver':lambda s:setattr(s,'s',s.s.replace('resilvered','resilver in progress')),
    'online':lambda s:setattr(s,'s',s.s.replace('REMOVED','ONLINE')),
    'multiple_faults':lambda s:setattr(s,'s',s.s.replace('ONLINE','FAULTED')),
    'counter':lambda s:setattr(s,'s',s.s.replace('ONLINE       0','ONLINE       1')),
    'uefi':lambda s:setattr(s,'boot','UEFI'),
    'gpt':lambda s:s.b['children'].append(copy.deepcopy(s.used['children'][0])),
    'source':lambda s:s.a.update(serial='CHANGED'),
    'other_node':lambda s:setattr(z,'NODE','other'),
}.items():
    setattr(Wizard,'test_changed_'+name,mutation(fn))


class Installer(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name)
        env=patch.multiple(i,ROOT=root/'app',PM=root/'Nodes.pm',JS=root/'pvemanagerlib.js',
                           TK=root/'tk.js',SYSTEM=root/'system',RUNTIME=root/'runtime',STATE=root/'state')
        env.start()
        self.addCleanup(env.stop)
        durable=patch.object(i.ledger,'ROOT',root/'records')
        durable.start()
        self.addCleanup(durable.stop)
        i.ledger.initialize()
        i.PM.write_bytes(b'package PVE::API2::Nodes::Nodeinfo;\n1;')
        i.JS.write_bytes(b'/* unmodified vendor bundle */')
        i.TK.write_bytes(b'ZFSDetail')
        self.gz=Path(str(i.JS)+'.gz')
        self.gz.write_bytes(gzip.compress(i.JS.read_bytes()))
        self.before={p:p.read_bytes() for p in (i.PM,i.JS,i.TK,self.gz)}
        self.original_check=i.live_check
        for name in ('probe','service_flags','restart','live_check'):
            m=patch.object(i,name,return_value=['-T'] if name=='service_flags' else None)
            setattr(self,name,m.start())
            self.addCleanup(m.stop)

    def tearDown(self):
        for p,data in self.before.items():
            self.assertEqual(p.read_bytes(),data)

    def test_missing_ui_fails_before_success(self):
        with patch.object(i,'run') as command:
            with self.assertRaisesRegex(RuntimeError,'Missing UI bundle'):
                self.original_check()
            command.assert_not_called()

    def test_legacy_config_blocks_parallel_install(self):
        other=i.unit_file('pveproxy').parent/'85-ab-zfs.conf'
        other.parent.mkdir(parents=True)
        other.write_text('previous edition')
        with self.assertRaisesRegex(RuntimeError,'previous add-on'):
            i.check_previous()
        self.assertEqual(other.read_text(),'previous edition')

    def test_isolated_view(self):
        i.render()
        js=(i.RUNTIME/i.JS.name).read_bytes()
        self.assertIn(b'diskreplacewizard',js)
        self.assertIn(b'Ext.window.Window',js)
        self.assertNotIn(b'disk-replace-wizard arm',js)
        self.assertTrue(js.startswith(i.JS.read_bytes()))
        self.assertEqual(gzip.decompress((i.RUNTIME/self.gz.name).read_bytes()),js)

    def test_render_disabled_when_old_patch_present(self):
        i.PM.write_bytes(i.PM.read_bytes()+b'# DRW_ZFS_PATCH_v1')
        self.before[i.PM]=i.PM.read_bytes()
        with self.assertRaises(RuntimeError): i.render()
        self.assertFalse(i.RUNTIME.exists())

    def test_install_disable_repeat(self):
        i.enable()
        i.enable()
        self.assertEqual(self.restart.call_count,1)
        for n in i.SERVICES:
            self.assertTrue(i.installed(n))
            text=i.unit_file(n).read_text()
            self.assertIn('/usr/bin/perl -T -I/usr/lib/disk-replace-wizard -MDiskReplaceWizard /usr/bin/'+n+' start',text)
            self.assertEqual('BindReadOnlyPaths' in text,n=='pveproxy')
        i.render()
        i.disable()
        i.disable()
        self.assertFalse(any(i.installed(n) for n in i.SERVICES))
        self.assertFalse(i.RUNTIME.exists())
        self.assertEqual(self.restart.call_count,2)

    def test_other_extension_preserved(self):
        d=i.unit_file('pveproxy').parent
        d.mkdir(parents=True)
        other=d/'other.conf'
        other.write_text('foo')
        i.enable()
        i.disable()
        self.assertEqual(other.read_text(),'foo')

    def test_activation_rollback(self):
        self.live_check.side_effect=RuntimeError('test')
        with self.assertRaises(RuntimeError): i.enable()
        self.assertEqual(self.restart.call_count,2)
        self.assertFalse(any(i.installed(n) for n in i.SERVICES))

    def test_probe_failure_no_dropins(self):
        self.probe.side_effect=RuntimeError('test')
        with self.assertRaises(RuntimeError): i.enable()
        self.assertEqual(self.restart.call_count,0)
        self.assertFalse(i.SYSTEM.exists())

    def test_never_overwrite_another_dropin(self):
        p=i.unit_file('pveproxy')
        p.parent.mkdir(parents=True)
        p.write_text('[Service]\n# custom')
        for action in (i.enable,i.disable):
            with self.assertRaises(RuntimeError): action()
        self.assertEqual(p.read_text(),'[Service]\n# custom')
        self.assertEqual(self.restart.call_count,0)

    def test_vendor_upgrade_not_reverted(self):
        i.enable()
        i.render()
        i.JS.write_bytes(b'new release')
        self.gz.write_bytes(gzip.compress(i.JS.read_bytes()))
        self.before.update({p:p.read_bytes() for p in (i.JS,self.gz)})
        i.render()
        self.assertTrue((i.RUNTIME/i.JS.name).read_bytes().startswith(b'new release'))
        i.disable()

    def test_refuse_removal_during_resilver(self):
        i.STATE.mkdir(mode=0o700)
        (i.STATE/'123.boot').write_text('pending')
        with self.assertRaises(RuntimeError),i.maintenance(): self.fail()

    def test_exclusive_maintenance(self):
        with patch.object(z,'BASE',i.STATE):
            with i.maintenance(),self.assertRaises(z.Stop),z.lock(): self.fail()

    def test_cleanup_only_own_plans(self):
        i.STATE.mkdir(mode=0o700)
        for name in ['a'*32,'a'*48+'.web','other.txt','1.boot']:
            (i.STATE/name).write_text('test')
        i.invalidate()
        self.assertEqual(sorted(p.name for p in i.STATE.iterdir()),['1.boot','other.txt'])
