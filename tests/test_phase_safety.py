"""Identity, pre-submission refusal and observation of synthetic writers."""
import contextlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import test_core as fixtures
from test_core import A,B,C,OLD,G,z

PORT=z.PORT+'pci-0000:03:00.0-ata-4'
LEAF=PORT+'-part3'


class PhaseSafety(unittest.TestCase):
    def setUp(self):
        w=self.w=fixtures.Wizard()
        self.addCleanup(w.doCleanups)
        w.setUp()
        w.replace(z,'WORKER','')

    def port(self):
        w=self.w
        w.s=w.s.replace(OLD,LEAF)
        def command(*a,**kw):
            result=w.command(*a,**kw)
            return result.replace(LEAF,G) if a[:3]==('zpool','status','-g') else result
        z.run.side_effect=command

    def plan(self):
        w=self.w
        inv=w.web('inventory',leaf=LEAF)
        dest=next(x for x in inv['choices'] if x['path']==B)
        return w.web('plan',leaf=LEAF,dest=B,tag=inv['tag'],choice=dest['tag'])

    def test_reused_port_is_not_source_identity(self):
        w=self.w
        self.port()
        w.links[PORT]='/dev/sdc'
        r=self.plan()
        self.assertEqual((r['sourceKind'],r['source']),('ZFS GUID',G))
        self.assertIn(z.tr('occupant'),r['summary'])
        inv=w.web('inventory',leaf=LEAF)
        self.assertNotIn(C,[x['path'] for x in inv['choices']])
        with self.assertRaises(z.Stop): z.inspect('rpool',LEAF,C)
        with self.assertRaises(z.Stop):
            w.web('authorize',token=r['token'],source=w.c['serial'],target=r['target'],confirm=r['phrase'],ack='1')
        self.assertFalse(w.writes)

    def test_unoccupied_port_uses_guid(self):
        self.port()
        self.assertEqual(self.plan()['source'],G)

    def test_healthy_alias_rejected_by_backend(self):
        w=self.w
        self.port()
        for aliases in ({PORT:'/dev/sda'},{LEAF:'/dev/sda3'},{PORT:'/dev/sdc',LEAF:'/dev/sda3'}):
            with self.subTest(aliases=aliases),patch.dict(w.links,aliases):
                with self.assertRaises(z.Stop): w.web('inventory',leaf=LEAF)
                with self.assertRaises(z.Stop): z.inspect('rpool',LEAF,B)
        self.assertFalse(w.writes)

    def test_origin_port_change_invalidates_approval(self):
        w=self.w
        self.port()
        r=self.plan()
        params=dict(token=r['token'],source=G,target=r['target'],confirm=r['phrase'],ack='1')
        proof=w.web('authorize',**params)['proof']
        w.links[PORT]='/dev/sdc'
        with self.assertRaises(z.Stop): w.web('apply',proof=proof,**params)
        self.assertFalse(w.writes)

    def test_non_ata_reference_requires_evidence(self):
        w=self.w
        t=z.topology('rpool')
        t['old']['path']=z.PREFIX+'scsi-legacy-part3'
        w.links[t['old']['path']]='/dev/sdc'
        self.assertEqual(z.old_identity(t,w.devices,w.links)['serial'],G)
        t['old']['path']=z.PREFIX+'wwn-0x123456-part3'
        w.links[t['old']['path']]='/dev/sdc'
        with self.assertRaises(z.Stop): z.old_identity(t,w.devices,w.links)

    def test_same_device_number_rejected(self):
        w=self.w
        w.b['maj:min']=w.a['maj:min']
        with self.assertRaises(z.Stop): z.inspect('rpool',OLD,B)

    def test_new_label_protects_target(self):
        self.w.b['label']='previous-use'
        self.assertEqual(self.w.review_web()['blocked'],z.tr('protected'))

    def test_raw_data_warning_for_every_locale(self):
        w=self.w
        for lang,text in z.TEXT.items():
            with self.subTest(lang=lang):
                z.language(lang)
                self.assertIn(text['unrecognized'],w.review_web()['summary'])

    def test_data_disk_rechecks_pool_under_lock(self):
        w=self.w
        w.root='other/ROOT/pve'
        w.s=w.s.replace(OLD,OLD[:-6]).replace(A+'-part3',A)
        w.a['children']=[]
        @contextlib.contextmanager
        def reconfigured(*args):
            w.poolguid='9999999'
            yield
        z.reservation.side_effect=reconfigured
        with self.assertRaises(z.Stop): z.execute(z.inspect('rpool',OLD[:-6],B),'unused')
        self.assertFalse(w.writes)
        self.assertEqual(next(z.ledger.records())['phase'],'CANCELLED')

    def test_recovery_refuses_alias_to_healthy_disk(self):
        w=self.w
        w.boot_web()
        w.links[B]='/dev/sda'
        self.assertFalse(w.web('status')['ready'])
        with self.assertRaises(z.Stop): w.web('boot',**w.action)
        self.assertEqual(len(w.writes),2)

    def test_unknown_outcome_not_recorded_as_refusal(self):
        w=self.w
        w.ready()
        def fail(*args):
            if args[:2]==('zpool','replace'): raise z.Stop('response lost')
        w.hook=fail
        with self.assertRaises(z.Stop): w.apply()
        r=z.ledger.active()
        self.assertEqual(r['phase'],'REPLACE_SUBMITTING')
        self.assertNotIn('refused_before_submission',r['facts'])
        self.assertFalse(w.web('status')['ready'])


def during_reservation(index,kind):
    def trial(self):
        w=self.w
        @contextlib.contextmanager
        def reserve(f,path,part=None):
            if len(w.writes)==index:
                if kind=='pool': w.poolguid='9999999'
                elif kind=='task': z.check_tasks.side_effect=z.Stop('busy')
                elif kind=='disk': w.seq='999'
                elif kind=='reservation': raise BlockingIOError('locked')
                elif kind=='mounted': z.usage.side_effect=z.Stop('in use')
            yield
        with patch.object(z,'check_tasks'):
            z.reservation.side_effect=reserve
            with self.assertRaises((z.Stop,BlockingIOError)):
                w.boot_web()
                w.web('boot',**w.action)
        self.assertEqual(len(w.writes),index)
        r=next(z.ledger.records())
        self.assertEqual(r['phase'],['CANCELLED','GPT_VERIFIED','BOOT_PENDING','ESP_FORMATTED'][index])
        self.assertEqual(r['facts']['refused_before_submission'],
                         ['GPT_WRITING','REPLACE_SUBMITTING','ESP_FORMATTING','BOOT_INITIALIZING'][index])
        self.assertNotIn(C,str(w.writes))
        self.assertNotIn(A,str(w.writes))
        if index>=2:
            with self.assertRaises(z.Stop): w.web('boot',**w.action)
            self.assertEqual(len(w.writes),index)
    return trial


for index,phase in enumerate(['gpt','replace','format','init']):
    for reason in ('pool','task','disk','reservation','mounted'):
        setattr(PhaseSafety,'test_'+reason+'_during_'+phase,during_reservation(index,reason))


class TaskMonitor(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base=patch.object(z,'BASE',Path(tmp.name))
        base.start()
        self.addCleanup(base.stop)
        self.record=dict(id='a'*32,events=[{}])

    def test_no_kill_or_replay_and_activity_recovers(self):
        proc=Mock(pid=321)
        seen=[]
        def sample(timeout):
            seen.append(json.loads(z.watch_file(self.record['id']).read_bytes()))
            if len(seen)<4: raise subprocess.TimeoutExpired('fixture',timeout)
            return ('ok','')
        proc.communicate.side_effect=sample
        with patch.object(z,'io_counters',side_effect=[(1,),(1,),(1,),(2,)]), \
             patch.object(z.time,'monotonic',side_effect=[0,0,119,120,125]):
            self.assertEqual(z.monitor_process(proc,(self.record['id'],1)),('ok',''))
        self.assertEqual([x['monitor'] for x in seen],['RUNNING','RUNNING','STALLED','RUNNING'])
        self.assertIsNotNone(seen[-1]['lastActivity'])
        proc.kill.assert_not_called()
        proc.terminate.assert_not_called()

    def test_reject_stale_or_other_step(self):
        path=z.watch_file(self.record['id'])
        for seq,clock in ((2,100),(1,0),(1,101)):
            z.ledger.atomic(path,z.ledger.encode(dict(sequence=seq,sampleClock=clock,monitor='RUNNING')))
            with patch.object(z.time,'monotonic',return_value=100):
                self.assertEqual(z.watch_status(self.record),dict(monitor='UNKNOWN'))

    def test_telemetry_failure_does_not_repeat_command(self):
        proc=Mock(pid=999)
        proc.communicate.return_value=('ok','')
        with patch.object(z.ledger,'atomic',side_effect=OSError),patch.object(z,'io_counters',return_value=None):
            z.monitor_process(proc,(self.record['id'],1))
        proc.communicate.assert_called_once()
        proc.kill.assert_not_called()

    def test_real_child_with_temporary_file_lock(self):
        with z.lock(),patch.object(z,'SAMPLE_SECONDS',0.02),patch.object(z,'writer_command',side_effect=lambda r,args:args):
            script="""import fcntl,sys,time
with open(sys.argv[1]) as f:
 try: fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
 except BlockingIOError: print('locked')
time.sleep(.07)
"""
            self.assertEqual(z.run(sys.executable,'-I','-c',script,str(z.BASE/'lock'),
                                   write=True,watch=(self.record['id'],1,None)),'locked')
            self.assertFalse(z.watch_file(self.record['id']).exists())


class Interrupted(BaseException):
    """Simulated process disappearance immediately after a journal commit."""


def interrupt_after(phase,expected_count):
    def trial(self):
        w=self.w
        original=z.ledger.advance
        def persist_then_stop(record,state,**facts):
            original(record,state,**facts)
            if state==phase:
                raise Interrupted
        with patch.object(z.ledger,'advance',side_effect=persist_then_stop),self.assertRaises(Interrupted):
            if phase=='RESILVERING':
                w.ready()
                w.apply()
                w.s=w.s.replace(OLD,B+'-part3').replace('REMOVED','ONLINE').replace('DEGRADED','ONLINE')
                w.s=w.s.replace('resilvered','resilver in progress')
                w.web('status')
            else:
                w.boot_web()
                w.web('boot',**w.action)
        r=next(z.ledger.records())
        self.assertEqual(r['phase'],phase)
        self.assertEqual(len(w.writes),expected_count)
        with tempfile.TemporaryDirectory() as runtime,patch.object(z,'BASE',Path(runtime)):
            w.boot_id='restart'
            w.seq='333'
            z.ledger.lab_enabled.side_effect=w.real_lab
            for _ in range(2):
                review=w.web('status')
                self.assertFalse(review['ready'])
                self.assertEqual(review['operation'],r['id'])
                if phase=='BOOT_VERIFIED':
                    self.assertEqual(review['action'],'attest')
                    self.assertNotIn('proof',review)
                else:
                    self.assertNotIn('proof',review)
                self.assertEqual(review['pending'],phase not in ('PREPARED','BOOT_VERIFIED'))
            self.assertEqual(len(w.writes),expected_count)
    return trial


for phase,total in [('PREPARED',0),('GPT_WRITING',0),('GPT_VERIFIED',1),
                    ('REPLACE_SUBMITTING',1),('RESILVERING',2),('ZFS_VERIFIED',2),
                    ('BOOT_PENDING',2),('ESP_FORMATTING',2),('ESP_FORMATTED',3),
                    ('BOOT_INITIALIZING',3),('BOOT_VERIFIED',4)]:
    setattr(PhaseSafety,'test_restart_after_'+phase.lower(),interrupt_after(phase,total))
