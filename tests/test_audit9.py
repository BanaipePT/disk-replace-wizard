"""Release invariants using synthetic devices and a real private journal."""
import errno
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock,patch

import test_core as fixtures
from test_core import A,B,C,z
from test_audit7 import PHASES,REAL_RUN
from test_recovery import confirmation


class Recovery(unittest.TestCase):
    def setUp(self):
        w=self.w=fixtures.Wizard()
        self.addCleanup(w.doCleanups)
        w.setUp()

    def flow(self):
        self.w.boot_web()
        self.w.web('boot',**self.w.action)

    def test_confirmed_non_launch_may_retry_init_once(self):
        w=self.w
        w.boot_web()
        def command(*args,**kw):
            if args[:2]==('proxmox-boot-tool','init'):
                raise z.NotLaunched('no child')
            return w.command(*args,**kw)
        z.run.side_effect=command
        with self.assertRaises(z.NotLaunched):
            w.web('boot',**w.action)
        z.run.side_effect=w.command
        state=w.web('status')
        self.assertEqual((state['execution'],state['action']),('NOT_STARTED','init'))
        with self.assertRaises(z.Stop): w.web('boot',**w.action)
        w.web('boot',**confirmation(state))
        self.assertEqual(w.web('status')['phase'],'BOOT_VERIFIED')
        self.assertEqual([x[1] for x in w.writes[2:]],['format','init'])

    def test_interrupted_after_effect_requires_all_files(self):
        w=self.w
        def command(*args,**kw):
            result=w.command(*args,**kw)
            if args[:2]==('proxmox-boot-tool','init'):
                raise OSError(errno.EIO,'worker lost')
            return result
        z.run.side_effect=command
        with self.assertRaises(OSError): self.flow()
        name='/initrd.img-test'
        original=w.files[name]
        w.files[name]=b'changed'
        for _ in range(2):
            state=w.web('status')
            self.assertTrue(state['uncertain'])
            self.assertNotIn('proof',state)
            self.assertEqual(state['phase'],'BOOT_INITIALIZING')
        w.files[name]=original
        state=w.web('status')
        self.assertEqual(state['phase'],'BOOT_VERIFIED')
        self.assertNotIn('execution',state)
        self.assertFalse(state['pending'])
        self.assertEqual(len(w.writes),4)

    def test_boot_cannot_finish_at_zfs(self):
        w=self.w
        w.arm_web()
        w.web('apply',**w.intent)
        r=z.ledger.active()
        z.ledger.advance(r,'ZFS_VERIFIED',new_guid='999')
        with self.assertRaises(z.ledger.JournalError): z.ledger.advance(r,'COMPLETE')
        self.assertEqual(z.ledger.active()['phase'],'ZFS_VERIFIED')

    def test_old_read_only_history_survives(self):
        self.flow()
        record=next(z.ledger.records())
        events=record['events']
        # A v0.9 journal used COMPLETE after init without a separate boot test.
        record['version']=1
        record['phase']=events[-1]['phase']='COMPLETE'
        events.insert(-1,dict(events[-2]))
        for i,event in enumerate(events,1): event['seq']=i
        z.ledger._persist(record,record)
        self.assertIsNone(z.ledger.active())
        self.assertEqual(z.ledger.read(record['id'])['phase'],'COMPLETE')


def interrupted(index,point):
    def trial(self):
        w=self.w
        def command(*args,write=False,watch=None):
            if write and len(w.writes)==index:
                if point=='intent': raise OSError(errno.EIO,'before launch')
                return REAL_RUN(*args,write=True,watch=watch)
            return w.command(*args,write=write,watch=watch)
        z.run.side_effect=command
        # A BaseException simulates losing the worker before it can record UNKNOWN.
        failure={'lost':OSError(errno.EIO,'monitor'),'started':SystemExit(1)}.get(point)
        child=Mock(pid=321,returncode=5 if point=='failed' else 0)
        with patch.object(z.subprocess,'Popen',return_value=child) as launch, \
             patch.object(z,'monitor_process',side_effect=failure,return_value=('','')) as monitor:
            expected={'intent':OSError,'started':SystemExit,'lost':OSError,'failed':z.Stop}.get(point)
            if expected:
                with self.assertRaises(expected): self.flow()
            else:
                with self.assertRaises(z.Stop): self.flow()
        if point=='intent': launch.assert_not_called()
        else: launch.assert_called_once()
        r=z.ledger.active()
        self.assertEqual(r['phase'],PHASES[index])
        event=r['events'][-1]
        self.assertEqual(event.get('execution'),dict(intent=None,started='STARTED',lost='UNKNOWN',
                                                     failed='EXITED',unverified='EXITED')[point])
        for reboot in (False,True):
            if reboot: w.boot_id='new-session'
            for _ in range(2):
                state=w.web('status')
                self.assertFalse(state['ready'])
                self.assertTrue(state['pending'])
                self.assertNotIn('proof',state)
                self.assertNotIn('action',state)
                self.assertEqual(state['phase'],PHASES[index])
            with self.assertRaises(z.Stop): z.next_action(r)
            with self.assertRaises(z.ledger.JournalError): z.ledger.advance(r,PHASES[index])
            if index>=2:
                with self.assertRaises(z.Stop): w.web('boot',**w.action)
                with self.assertRaises(z.Stop): z.boot(r['id'])
        self.assertEqual(len(w.writes),index)
        for args in w.writes:
            self.assertNotIn(A,args)
            self.assertNotIn(C,args)
            self.assertIn(args[-1],(B,B+'-part2',B+'-part3'))
        child.kill.assert_not_called()
    return trial


for index,phase in enumerate(PHASES):
    for point in ['intent','started','lost','failed','unverified']:
        setattr(Recovery,'test_'+phase.lower()+'_'+point,interrupted(index,point))


class Monitor(unittest.TestCase):
    def test_partial_io_does_not_prove_idle(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(z,'BASE',Path(tmp)),patch.object(z,'PROC',Path(tmp)):
            folder=Path(tmp)/'321'
            (folder/'task/321').mkdir(parents=True)
            (folder/'stat').write_text('321 (child) S '+'0 '*18+'255')
            def io(count):
                (folder/'io').write_text(f'read_bytes: 0\nwrite_bytes: {count}\nrchar: 0\nwchar: 1')
            io(1)
            proc=Mock(pid=321)
            seen=[]
            def sample(timeout):
                seen.append(json.loads(z.watch_file('a'*32).read_bytes()))
                io(2)
                if len(seen)==2: (folder/'io').unlink()
                if len(seen)<3: raise subprocess.TimeoutExpired('fixture',timeout)
                return ('ok','')
            proc.communicate.side_effect=sample
            with patch.object(z.time,'monotonic',side_effect=[0,0,180,360]):
                z.monitor_process(proc,('a'*32,1))
            self.assertEqual([x['monitor'] for x in seen],['UNKNOWN']*3)
            self.assertEqual([x['ioScope'] for x in seen],['PID','PID','UNKNOWN'])
            self.assertIsNotNone(seen[1]['lastActivity'])
            proc.kill.assert_not_called()
