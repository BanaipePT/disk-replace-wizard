"""Reproduce the third review with synthetic inventories and isolated journals."""
import contextlib
import errno
import itertools
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch, Mock

import test_core as fixtures
from test_core import A,B,C,OLD,REPORT,z

REAL_RUN=z.run
PHASES=['GPT_WRITING','REPLACE_SUBMITTING','ESP_FORMATTING','BOOT_INITIALIZING']
SAFE=['CANCELLED','GPT_VERIFIED','BOOT_PENDING','ESP_FORMATTED']


class Audit(unittest.TestCase):
    def setUp(self):
        w=self.w=fixtures.Wizard()
        self.addCleanup(w.doCleanups)
        w.setUp()
        w.replace(z,'WORKER','')

    def flow(self):
        self.w.boot_web()
        self.w.web('boot',**self.w.action)

    def test_nvme_swapped_after_approval(self):
        w=self.w
        new=z.PREFIX+'nvme-eui.5000000000000003'
        other=z.PREFIX+'nvme-eui.5000000000000004'
        w.links={n:v for n,v in w.links.items() if not n.startswith((B,C))}
        w.links.update({new:'/dev/nvme0n1',other:'/dev/nvme1n1'})
        w.b.update(kname='nvme0n1',serial=None,wwn='0x5000000000000003')
        w.c.update(kname='nvme1n1',serial=None,wwn='0x5000000000000004',pttype=None)
        inv=w.web('inventory',leaf=OLD)
        choice=next(x for x in inv['choices'] if x['path']==new)
        plan=w.web('plan',leaf=OLD,dest=new,tag=inv['tag'],choice=choice['tag'])
        self.assertEqual(plan['targetKind'],'WWN')
        args=dict(token=plan['token'],source=plan['source'],target=plan['target'],confirm=plan['phrase'],ack='1')
        proof=w.web('authorize',**args)['proof']
        w.links[new],w.links[other]=w.links[other],w.links[new]
        w.b['kname'],w.c['kname']=w.c['kname'],w.b['kname']
        w.b['maj:min'],w.c['maj:min']=w.c['maj:min'],w.b['maj:min']
        with self.assertRaises(z.Stop): w.web('apply',proof=proof,**args)
        self.assertFalse(w.writes)

    def test_secure_grub_needs_one_entry_with_both_files(self):
        w=self.w
        name='/grub/grub.cfg'
        w.files[name]=w.files[name].replace(b' initrd',b'}\nmenuentry "other" {\n initrd')
        z.firmware.return_value=('UEFI',True)
        w.boot=REPORT.replace('legacy bios','uefi')
        with self.assertRaises(z.Stop): self.flow()
        self.assertFalse(w.web('status')['ready'])
        self.assertEqual(len(w.writes),4)

    def test_busy_replacement_reports_scan_without_submitting(self):
        w=self.w
        w.arm_web()
        w.web('apply',**w.intent)
        r=z.ledger.active()
        count=len(w.writes)
        proc=Mock(pid=321)
        seen=[]
        def sample(timeout):
            seen.append(w.web('status'))
            if len(seen)==1:
                raise subprocess.TimeoutExpired('fixture',timeout)
            return ('ok','')
        proc.communicate.side_effect=sample
        scan='pool: rpool\nscan: resilver in progress 14% done'
        with z.lock(),patch.object(z,'io_counters',return_value=(0,)), \
             patch.object(z.time,'monotonic',side_effect=[0,0,0,6,6]), \
             patch.object(z,'zfs_sample',return_value=scan):
            z.monitor_process(proc,(r['id'],len(r['events']),r))
        self.assertIn(scan,seen[-1]['status'])
        self.assertFalse(seen[-1]['ready'])
        self.assertEqual(len(w.writes),count)

    def test_registry_lists_unavailable_and_present(self):
        w=self.w
        w.registry+='0000-FEED\n'
        r=w.review_web()
        for value in ('0000-FEED','CAFE-0101',w.a['serial'],z.tr('boot')):
            self.assertIn(value,r['summary'])
        state=w.boot_web()
        self.assertIn('0000-FEED',state['espNotice'])
        self.assertIn('CAFE-0101',state['espNotice'])
        w.registry+='AAAA-BBBB\n'
        with self.assertRaises(z.Stop): w.web('boot',**w.action)
        self.assertEqual(len(w.writes),2)

    def test_additional_esp_rebound(self):
        w=self.w
        w.c['children']=fixtures.layout('sdc')
        w.c['children'][1].update(uuid='AAAA-BBBB',fstype='vfat')
        w.registry+='AAAA-BBBB\n'
        w.boot+='\nAAAA-BBBB is configured with: grub (versions: test)'
        w.links['/dev/disk/by-uuid/AAAA-BBBB']='/dev/sdc2'
        r=w.boot_web()
        self.assertIn('AAAA-BBBB · '+w.c['serial'],r['espNotice'])
        w.c['children'][1]['partuuid']='changed'
        with self.assertRaises(z.Stop): w.web('boot',**w.action)
        self.assertEqual(len(w.writes),2)

    def test_duplicate_esp_uuid(self):
        w=self.w
        w.c['children']=fixtures.layout('sda')
        with self.assertRaises(z.Stop): w.review_web()
        self.assertEqual(w.writes,[])

    def test_versions_invalidate_approval(self):
        w=self.w
        w.arm_web()
        w.boot=w.boot.replace('versions: test','versions: test, 6.8.2-1-pve')
        with self.assertRaises(z.Stop): w.web('apply',**w.intent)
        self.assertFalse(w.writes)

    def test_changed_boot_dataset(self):
        w=self.w
        w.boot_web()
        w.root='rpool/ROOT/other'
        with self.assertRaises(z.Stop): w.web('boot',**w.action)
        self.assertEqual(len(w.writes),2)

    def test_disconnected_during_replace(self):
        w=self.w
        def disappear(*args):
            if args[:2]==('zpool','replace'):
                w.devices.remove(w.b)
                raise OSError(errno.ENODEV,'disconnected')
        w.hook=disappear
        with self.assertRaises(OSError): self.flow()
        for _ in range(2):
            r=w.web('status')
            self.assertTrue(r['uncertain'])
            self.assertFalse(r['ready'])
        self.assertEqual(len(w.writes),2)

    def test_no_retry_after_reboot_inside_format(self):
        w=self.w
        def disappear(*a):
            if a[:2]==('proxmox-boot-tool','format'):
                w.b['children'][1].update(fstype='vfat',uuid='ABCD-1234')
                w.boot_id='new'
                raise OSError(errno.EIO,'reboot')
        w.hook=disappear
        with self.assertRaises(OSError): self.flow()
        for _ in range(2):
            r=w.web('status')
            self.assertEqual(r['phase'],'ESP_FORMATTING')
            self.assertFalse(r['ready'])
        self.assertEqual(len(w.writes),3)

    def test_all_transition_pairs(self):
        # Independent reference, including rollback only for an unsubmitted writer.
        rows={'PREPARED':'GPT_WRITING REPLACE_SUBMITTING CANCELLED',
              'GPT_WRITING':'GPT_VERIFIED CANCELLED','GPT_VERIFIED':'REPLACE_SUBMITTING',
              'REPLACE_SUBMITTING':'RESILVERING ZFS_VERIFIED GPT_VERIFIED CANCELLED',
              'RESILVERING':'ZFS_VERIFIED','ZFS_VERIFIED':'BOOT_PENDING COMPLETE',
              'BOOT_PENDING':'ESP_FORMATTING','ESP_FORMATTING':'ESP_FORMATTED BOOT_PENDING',
              'ESP_FORMATTED':'BOOT_INITIALIZING','BOOT_INITIALIZING':'BOOT_INITIALIZING COMPLETE ESP_FORMATTED BOOT_VERIFIED',
              'BOOT_VERIFIED':'COMPLETE',
              'CANCELLED':'','COMPLETE':''}
        prefixes={'PREPARED':[]}
        for phase in rows:
            for dest in rows[phase].split():
                prefixes.setdefault(dest,prefixes[phase]+[phase])
        for before,after in itertools.product(rows,repeat=2):
            with self.subTest(before=before,after=after):
                events=[dict(phase=x,seq=i+1,at=0,pid=1,worker='') for i,x in enumerate(prefixes[before]+[before,after])]
                record=dict(version=1,id='c'*32,phase=after,events=events,facts={},worker='',
                            snapshot=dict(fixed=dict(profile='boot' if 'GPT_WRITING' in prefixes[before] else 'data',topology=dict(pool='p'))))
                if after in rows[before].split():
                    z.ledger._persist(record,record)
                else:
                    with self.assertRaises(z.ledger.JournalError):
                        z.ledger._persist(record,record)

    def test_exited_process_is_not_successful_verification(self):
        w=self.w
        w.simulate()
        r=z.ledger.start(z.load(w.token))
        z.ledger.advance(r,'GPT_WRITING')
        with patch.object(z.subprocess,'Popen',return_value=Mock(pid=321,returncode=5)), \
             patch.object(z,'monitor_process',return_value=('','failure')):
            with self.assertRaises(z.Stop): REAL_RUN('fixture',write=True,watch=(r['id'],2,r))
        event=z.ledger.active()['events'][-1]
        self.assertEqual((event['phase'],event['execution'],event['exitCode']),('GPT_WRITING','EXITED',5))
        with self.assertRaises(z.Stop): z.reconcile(r)
        with self.assertRaises(z.ledger.JournalError): z.ledger.advance(r,'GPT_VERIFIED')
        with self.assertRaises(z.ledger.JournalError):
            z.ledger.advance(r,'CANCELLED',refused_before_submission='GPT_WRITING')

    def test_observer_tracks_child_and_worker_start_time(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(z,'PROC',Path(tmp)):
            for pid,kids in ((10,'11'),(11,'')):
                d=Path(tmp)/str(pid)
                t=d/'task'/str(pid)
                t.mkdir(parents=True)
                (t/'children').write_text(kids)
                (d/'io').write_text('read_bytes: 0\nwrite_bytes: 0\nrchar: 0\nwchar: 1')
            (Path(tmp)/'11/stat').write_text('11 (child) S 10 '+'0 '*17+'256')
            (Path(tmp)/'10/stat').write_text('10 (worker task) S '+'0 '*18+'255')
            self.assertEqual(z.worker_state('UPID:lab-01:A:FF:x'),'RUNNING')
            self.assertEqual(z.worker_state('UPID:lab-01:A:FE:x'),'UNKNOWN')
            first=z.io_counters(10)
            self.assertEqual(set(first),{10,11})
            (d/'io').write_text('read_bytes: 1\nwrite_bytes: 0\nrchar: 0\nwchar: 1')
            self.assertNotEqual(first,z.io_counters(10))
            (d/'io').unlink()
            self.assertIsNone(z.io_counters(10))

    def test_scan_timeout_and_different_pool(self):
        for result in (subprocess.TimeoutExpired('zpool',2),OSError(),Mock(returncode=0,stdout='pool: other')):
            with patch.object(z.subprocess,'run',side_effect=[result]):
                self.assertEqual(z.zfs_sample('rpool'),'')
        text='pool: rpool\nscan: resilver in progress 14% done'
        with patch.object(z.subprocess,'run',return_value=Mock(returncode=0,stdout=text)):
            self.assertEqual(z.zfs_sample('rpool'),text)


def inject(index,fault):
    def trial(self):
        w=self.w
        phase=PHASES[index]
        def command(*a,write=False,watch=None):
            if write and len(w.writes)==index:
                return REAL_RUN(*a,write=True,watch=watch)
            return w.command(*a,write=write,watch=watch)
        if fault in ('rename','sync'):
            sync=z.ledger.sync_dir
            rename=os.replace
            def fail_sync(folder):
                if any(z.ledger.read(f.stem)['phase']==phase for f in folder.glob('*.json')):
                    raise OSError(errno.EIO,'after rename')
                return sync(folder)
            def fail_rename(source,dest):
                if Path(dest).suffix=='.json' and json.loads(Path(source).read_bytes())['record']['phase']==phase:
                    raise OSError(errno.EIO,'before rename')
                return rename(source,dest)
            target=patch.object(z.ledger,'sync_dir',side_effect=fail_sync) if fault=='sync' else patch.object(os,'replace',side_effect=fail_rename)
            with target,self.assertRaises(OSError): self.flow()
            self.assertEqual(next(z.ledger.records())['phase'],phase if fault=='sync' else ('PREPARED' if not index else SAFE[index]))
        else:
            z.run.side_effect=command
            err=OSError(errno.EAGAIN,'synthetic')
            with patch.object(z.subprocess,'Popen',side_effect=[err if fault=='launch' else Mock(pid=999)]) as spawn, \
                 patch.object(z,'monitor_process',side_effect=err), \
                 self.assertRaises(z.NotLaunched if fault=='launch' else OSError):
                self.flow()
            spawn.assert_called_once()
            record=next(z.ledger.records())
            if fault=='launch':
                self.assertEqual(record['phase'],SAFE[index])
                self.assertEqual(record['events'][-1]['reason'],'NOT_STARTED')
                self.assertEqual(record['facts']['refused_before_submission'],phase)
            else:
                self.assertEqual(record['phase'],phase)
                self.assertEqual(record['events'][-1]['execution'],'UNKNOWN')
                self.assertNotIn('refused_before_submission',record['facts'])
        for _ in range(2): w.web('status')
        self.assertEqual(len(w.writes),index)
        if index>=2:
            with self.assertRaises(z.Stop): w.web('boot',**w.action)
            self.assertEqual(len(w.writes),index)
    return trial


def swap(stage,perm):
    def trial(self):
        w=self.w
        w.c.update(serial='DEMONEW0004',wwn='0x5000000000000004',pttype=None)
        names=dict(zip(('sda','sdb','sdc'),perm))
        def switch():
            for link,path in w.links.items():
                w.links[link]='/dev/'+names[path[5:8]]+path[8:]
            for d in w.devices:
                for x in z.desc(d):
                    x['kname']=names[x['kname'][:3]]+x['kname'][3:]
                d['maj:min']=str(ord(d['kname'][-1]))
        if stage=='online':
            w.boot_web()
            switch()
            with self.assertRaises(z.Stop): w.web('boot',**w.action)
        else:
            w.arm_web()
            if stage=='approved':
                switch()
            else:
                @contextlib.contextmanager
                def reserve(*args):
                    switch()
                    yield
                z.reservation.side_effect=reserve
            with self.assertRaises(z.Stop): w.web('apply',**w.intent)
        self.assertEqual(len(w.writes),2 if stage=='online' else 0)
        self.assertNotIn(A,str(w.writes))
        self.assertNotIn(C,str(w.writes))
    return trial


def boot_fault(loader,fault):
    def trial(self):
        w=self.w
        z.firmware.return_value=('UEFI',loader=='grub')
        w.boot=REPORT.replace('legacy bios','uefi').replace('grub',loader)
        w.boot_web()
        base='/' if loader=='grub' else '/EFI/proxmox/test/'
        cfg='/grub/grub.cfg' if loader=='grub' else '/loader/entries/proxmox-test.conf'
        app='/EFI/proxmox/grubx64.efi' if loader=='grub' else '/EFI/systemd/systemd-bootx64.efi'
        if fault=='mismatch':
            w.files[base+'initrd.img-old']=w.files.pop(base+'initrd.img-test')
        elif fault=='truncated': w.files[base+'vmlinuz-test']=b'vmlinuz'
        elif fault=='corrupt': w.files[base+'initrd.img-test']=b'xnitrd.img-test'
        elif fault=='empty': w.files[base+'initrd.img-test']=b''
        elif fault=='efi': w.files[app]=b'not an EFI application'
        elif fault=='loader': w.files['/EFI/BOOT/BOOTX64.EFI']=w.files.pop(app)
        elif fault=='config': w.files[cfg]=w.files[cfg].replace(b'initrd.img-test',b'initrd.img-other')
        elif fault=='root': w.files[cfg]=w.files[cfg].replace(b'rpool',b'other')
        elif fault=='comment': w.files[cfg]=w.files[cfg].replace(b'linux /',b'#linux /')
        elif fault=='shim': del w.files['/EFI/proxmox/shimx64.efi']
        with self.assertRaises(z.Stop): w.web('boot',**w.action)
        for _ in range(2):
            state=w.web('status')
            self.assertEqual(state['phase'],'BOOT_INITIALIZING')
            self.assertFalse(state['ready'])
        self.assertEqual(len(w.writes),4)
    return trial


for i,stage in enumerate(PHASES):
    for fault in ('launch','after_start','rename','sync'):
        setattr(Audit,'test_'+fault+'_'+stage.lower(),inject(i,fault))
for stage in ('approved','reserved','online'):
    for perm in itertools.permutations(('sda','sdb','sdc')):
        if perm[1]!='sdb':
            setattr(Audit,'test_swap_'+stage+'_'+''.join(perm),swap(stage,perm))
for loader in ('grub','uefi'):
    for fault in ('mismatch','truncated','corrupt','empty','efi','loader','config','root','comment','shim'):
        if loader=='grub' or fault!='shim':
            setattr(Audit,'test_'+loader+'_'+fault,boot_fault(loader,fault))
