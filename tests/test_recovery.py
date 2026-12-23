"""Failure injection against synthetic storage only. Journals and file locks are real."""
import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import test_core as m
from test_core import A,B,C,OLD,G,z,i


def confirmation(r):
    return dict(token=r['token'],source=r['source'],target=r['target'],
                confirm=r['phrase'],ack='1',proof=r['proof'])


class Recovery(unittest.TestCase):
    def setUp(self):
        self.w=w=m.Wizard()
        self.addCleanup(w.doCleanups)
        w.setUp()
        w.replace(z,'WORKER','')

    def online(self):
        w=self.w
        w.s=w.s.replace(OLD,B+'-part3').replace('REMOVED','ONLINE').replace('DEGRADED','ONLINE')

    def stop_at(self,*prefix):
        def hook(*args):
            if args[:len(prefix)]==prefix:
                raise z.Stop('simulated I/O failure')
        self.w.hook=hook

    def test_journal_order_and_privacy(self):
        w=self.w
        w.arm_web()
        original=dict(w.intent)
        w.web('apply',_worker='UPID:lab-01:1234:',**w.intent)
        self.online()
        state=w.web('status')
        w.web('boot',**confirmation(state))
        r=z.ledger.read(state['operation'])
        self.assertEqual(r['events'][1]['worker'],'UPID:lab-01:1234:')
        self.assertEqual([x['phase'] for x in r['events']],[
            'PREPARED','GPT_WRITING','GPT_VERIFIED','REPLACE_SUBMITTING','ZFS_VERIFIED',
            'BOOT_PENDING','ESP_FORMATTING','ESP_FORMATTED','BOOT_INITIALIZING','BOOT_VERIFIED'])
        for value in (original['token'],original['proof'],state['proof']):
            self.assertNotIn(value,json.dumps(r))
        self.assertEqual(z.ledger.ROOT.stat().st_mode & 0o777,0o700)
        for file in z.ledger.ROOT.iterdir():
            self.assertEqual(file.stat().st_mode & 0o777,0o600)
        self.assertIsNone(z.ledger.active())

    def test_readonly_preview_but_no_cli_or_api_authorization(self):
        w=self.w
        z.ledger.lab_enabled.side_effect=w.real_lab
        w.simulate()
        self.assertEqual(w.plan['blocked'],z.tr('readonly'))
        with self.assertRaises(z.Stop): z.arm(w.token)
        w.review_web()
        with self.assertRaises(z.Stop): w.web('authorize',**w.intent)
        self.assertEqual(w.writes,[])

    def test_ufs_inspect_never_arm(self):
        w=self.w
        w.b.update(copy.deepcopy(w.used))
        result=w.review_web()
        self.assertIn('ufs',result['summary'])
        self.assertEqual(result['blocked'],z.tr('protected'))
        with self.assertRaises(z.Stop): w.web('authorize',**w.intent)
        self.assertFalse(w.writes)

    def test_existing_table_even_without_partitions(self):
        w=self.w
        w.b['pttype']='gpt'
        self.assertEqual(w.review_web()['blocked'],z.tr('protected'))
        with self.assertRaises(z.Stop): w.web('authorize',**w.intent)

    def test_lab_disabled_after_approval(self):
        w=self.w
        w.arm_web()
        z.ledger.lab_enabled.return_value=False
        with self.assertRaises(z.Stop): w.web('apply',**w.intent)
        self.assertFalse(w.writes)

    def test_global_lock_status_does_not_wait_or_touch_disks(self):
        w=self.w
        w.ready()
        w.apply()
        with z.lock(),patch.object(z,'run',side_effect=AssertionError):
            data=w.web('status')
            self.assertTrue(data['running'])
            self.assertFalse(data['ready'])
            self.assertIn('elapsed',data)
            self.assertEqual(data['operation'],w.token)
            with self.assertRaises(z.Stop): z.boot(w.token)

    def test_recreated_runtime_old_proof_rejected(self):
        w=self.w
        record=w.boot_web()
        with tempfile.TemporaryDirectory() as tmp,patch.object(z,'BASE',Path(tmp)):
            w.boot_id='another-boot'
            w.seq='765'
            state=w.web('status')
            self.assertEqual(state['operation'],record['operation'])
            self.assertTrue(state['ready'])
            with self.assertRaises(z.Stop): w.web('boot',**w.action)
            self.assertEqual(len(w.writes),2)
            w.web('boot',**confirmation(state))
            self.assertEqual(w.web('status')['phase'],'BOOT_VERIFIED')

    def test_reboot_wrong_physical_disk(self):
        w=self.w
        w.boot_web()
        w.boot_id='other'
        w.links[B]='/dev/sdc'
        self.assertFalse(w.web('status')['ready'])
        self.assertEqual(len(w.writes),2)

    def test_reboot_by_path_unproven(self):
        w=self.w
        port=z.PORT+'pci-0000:03:00.0-ata-4'
        w.b.update(serial=None,wwn=None)
        for suffix in ('','-part1','-part2','-part3'):
            w.links[port+suffix]=w.links.pop(B+suffix)
        inv=w.web('inventory',leaf=OLD)
        d=next(x for x in inv['choices'] if x['path']==port)
        plan=w.web('plan',leaf=OLD,dest=port,tag=inv['tag'],choice=d['tag'])
        req=dict(token=plan['token'],source=plan['source'],target=plan['target'],confirm=plan['phrase'],ack='1')
        proof=w.web('authorize',**req)['proof']
        w.web('apply',**req,proof=proof)
        w.boot_id='other'
        with self.assertRaises(z.Stop): z.current_fixed(z.ledger.active())
        self.assertFalse(w.web('status')['ready'])

    def test_gpt_reread_interruption_continue_only_replace(self):
        w=self.w
        w.ready()
        self.stop_at('blockdev')
        with self.assertRaises(z.Stop): w.apply()
        self.assertEqual(z.ledger.active()['phase'],'GPT_WRITING')
        w.hook=lambda *a:None
        r=w.web('status')
        self.assertEqual(r['phase'],'GPT_VERIFIED')
        self.assertEqual(r['action'],'replace')
        self.assertEqual(len(w.writes),1)
        w.web('boot',**confirmation(r))
        self.assertEqual(w.writes[1:], [('zpool','replace','rpool',G,B+'-part3')])
        self.assertFalse(w.web('status')['ready'])

    def test_changed_pool_after_gpt_persists(self):
        w=self.w
        w.ready()
        def hook(*args):
            if args[0]=='blockdev': w.poolguid='55'
        w.hook=hook
        with self.assertRaises(z.Stop): w.apply()
        for _ in range(2):
            r=w.web('status')
            self.assertTrue(r['pending'] and r['uncertain'])
            self.assertFalse(r['ready'])
        self.assertEqual(len(w.writes),1)

    def test_replace_lost_response_never_replay(self):
        w=self.w
        w.arm_web()
        def hook(*args):
            if len(w.writes)==2 and args[0:2]==('zpool','status'):
                raise z.Stop('response lost')
        w.hook=hook
        with self.assertRaises(z.Stop): w.web('apply',**w.intent)
        self.assertEqual(w.web('status')['phase'],'REPLACE_SUBMITTING')
        with self.assertRaises(z.Stop): w.web('apply',**w.intent)
        w.hook=lambda *a:None
        self.online()
        self.assertEqual(w.web('status')['action'],'format')
        self.assertEqual(len(w.writes),2)

    def test_wrong_peer_guid_prevents_esp(self):
        w=self.w
        w.boot_web()
        def command(*args,**kwargs):
            result=w.command(*args,**kwargs)
            return result.replace('888','887') if args[:3]==('zpool','status','-g') else result
        z.run.side_effect=command
        self.assertFalse(w.web('status')['ready'])
        with self.assertRaises(z.Stop): w.web('boot',**w.action)
        self.assertEqual(len(w.writes),2)

    def test_format_failure_unknown_no_retry(self):
        w=self.w
        w.boot_web()
        self.stop_at('proxmox-boot-tool','format')
        with self.assertRaises(z.Stop): w.web('boot',**w.action)
        r=w.web('status')
        self.assertTrue(r['uncertain'])
        self.assertFalse(r['ready'])
        self.assertEqual(r['phase'],'ESP_FORMATTING')
        self.assertEqual(len(w.writes),3)

    def test_format_response_lost_vfat_verified_only_init(self):
        w=self.w
        w.boot_web()
        self.stop_at('udevadm')
        with self.assertRaises(z.Stop): w.web('boot',**w.action)
        state=w.web('status')
        self.assertEqual(state['action'],'init')
        w.web('boot',**confirmation(state))
        self.assertEqual([a[1] for a in w.writes[2:]],['format','init'])

    def test_init_failure_no_second_format_or_old_proof(self):
        w=self.w
        w.boot_web()
        self.stop_at('proxmox-boot-tool','init')
        with self.assertRaises(z.Stop): w.web('boot',**w.action)
        state=w.web('status')
        self.assertEqual(state['phase'],'BOOT_INITIALIZING')
        self.assertTrue(state['uncertain'])
        self.assertFalse(state['ready'])
        self.assertNotIn('proof',state)
        w.hook=lambda *a:None
        with self.assertRaises(z.Stop): w.web('boot',**w.action)
        self.assertEqual([a[1] for a in w.writes[2:]],['format','init'])
        self.assertTrue(w.web('status')['pending'])

    def test_init_complete_but_verification_interrupted(self):
        w=self.w
        w.boot_web()
        self.stop_at('mdir','-i',B+'-part2')
        with self.assertRaises(z.Stop): w.web('boot',**w.action)
        self.assertFalse(w.web('status')['ready'])
        w.hook=lambda *a:None
        self.assertEqual(w.web('status')['phase'],'BOOT_VERIFIED')
        self.assertEqual(len(w.writes),4)

    def test_uuid_change_after_init_failure(self):
        w=self.w
        w.boot_web()
        self.stop_at('proxmox-boot-tool','init')
        with self.assertRaises(z.Stop): w.web('boot',**w.action)
        w.b['children'][1]['uuid']='5678-DEAD'
        self.assertFalse(w.web('status')['ready'])
        self.assertEqual(len(w.writes),4)

    def test_second_plan_blocked_while_uncertain(self):
        w=self.w
        w.ready()
        self.stop_at('sgdisk','--verify')
        with self.assertRaises(z.Stop): w.apply()
        w.c.update(pttype=None)
        inv=w.web('inventory',leaf=OLD)
        d=next(x for x in inv['choices'] if x['path']==C)
        r=w.web('plan',leaf=OLD,dest=C,tag=inv['tag'],choice=d['tag'])
        self.assertEqual(r['blocked'],z.tr('busy'))
        with self.assertRaises(z.Stop):
            w.web('authorize',token=r['token'],source=r['source'],target=r['target'],confirm=r['phrase'],ack='1')
        self.assertEqual(len(w.writes),1)

    def test_corrupt_record_fails_closed(self):
        w=self.w
        w.ready()
        w.apply()
        file=z.ledger.path_for(w.token)
        file.write_bytes(b'{')
        self.assertEqual(w.web('status')['phase'],'NEEDS_REVIEW')
        with patch.object(i,'STATE',z.BASE),self.assertRaises(RuntimeError),i.maintenance(): self.fail()
        file.unlink()
        self.assertEqual(w.web('status')['phase'],'NEEDS_REVIEW')

    def test_journal_mismatch_or_unexpected_transition(self):
        w=self.w
        w.ready()
        w.apply()
        r=z.ledger.active()
        with self.assertRaises(z.ledger.JournalError): z.ledger.advance(r,'COMPLETE')
        with self.assertRaises(z.ledger.JournalError): z.ledger.read('../tmp')
        path=z.ledger.path_for(r['id'])
        path.chmod(0o644)
        with self.assertRaises(z.ledger.JournalError): z.ledger.active()
        path.chmod(0o600)
        path.write_bytes(path.read_bytes().replace(b'REPLACE_SUBMITTING',b'COMPLETE'))
        self.assertEqual(w.web('status')['phase'],'NEEDS_REVIEW')

    def test_maintenance_checks_data_pending_after_runtime_loss(self):
        w=self.w
        w.root='other/ROOT/pve'
        w.s=w.s.replace(OLD,OLD[:-6]).replace(A+'-part3',A)
        w.a['children']=[]
        z.execute(z.inspect('rpool',OLD[:-6],B),'temporary')
        with tempfile.TemporaryDirectory() as tmp,patch.object(i,'STATE',Path(tmp)):
            with self.assertRaises(RuntimeError),i.maintenance(): self.fail()
            with i.maintenance(emergency=True): self.assertTrue(z.ledger.active())
            self.assertEqual(len(w.writes),1)

    def test_disk_reservation_refuses_wrong_major_minor(self):
        w=self.w
        w.simulate()
        f=z.load(w.token)['fixed']
        with patch.object(os,'open',return_value=50),patch.object(os,'close') as close, \
             patch.object(z.fcntl,'flock'),patch.object(os,'fstat',return_value=m.Mock(st_mode=0o060000,st_rdev=0)):
            with self.assertRaises(z.Stop),w.real_reservation(f,B): self.fail()
            close.assert_called_once_with(50)
            self.assertNotIn(50,z.HELD)

    def test_permissions_fail_closed(self):
        w=self.w
        marker=z.BASE/'lab-writes'
        z.ledger.atomic(marker,b'v1.0.0-beta\n')
        self.assertTrue(w.real_lab(z.BASE))
        marker.chmod(0o644)
        with self.assertRaises(z.ledger.JournalError): w.real_lab(z.BASE)


    def test_resilver_checks_group_and_remembers_new_guid(self):
        w=self.w
        w.ready()
        w.apply()
        self.online()
        clear=w.s
        w.s=clear.replace('resilvered','resilver in progress')
        r=w.web('status')
        self.assertEqual(r['phase'],'RESILVERING')
        self.assertFalse(r['ready'])
        self.assertEqual(z.ledger.active()['facts']['new_guid'],'999')
        w.s=clear
        def wrong_guid(*args,**kw):
            value=w.command(*args,**kw)
            return value.replace('999','111') if args[:3]==('zpool','status','-g') else value
        z.run.side_effect=wrong_guid
        self.assertFalse(w.web('status')['ready'])
        z.run.side_effect=w.command
        self.assertEqual(w.web('status')['action'],'format')
        self.assertEqual(len(w.writes),2)

    def test_replacing_tree_binds_slot_and_group(self):
        w=self.w
        w.ready()
        w.apply()
        path=w.s.replace('resilvered','resilver in progress').replace(
            '            '+OLD+'  REMOVED      0     0     0',
            '            replacing-0 DEGRADED 0 0 0\n              '+OLD+' REMOVED 0 0 0\n              '+B+'-part3 ONLINE 0 0 0')
        def trees(*args,**kw):
            if args[:3]==('zpool','status','-P'): return path
            if args[:3]==('zpool','status','-g'):
                return (path.replace('mirror-0','777').replace('replacing-0','555').replace(OLD,G)
                        .replace(A+'-part3','888').replace(B+'-part3','999'))
            return w.command(*args,**kw)
        z.run.side_effect=trees
        self.assertEqual(w.web('status')['phase'],'RESILVERING')
        # Cleanup of replacing-N can outlast the resilver.
        path=path.replace('resilver in progress','resilvered')
        state=w.web('status')
        self.assertEqual(state['phase'],'RESILVERING')
        self.assertFalse(state.get('uncertain'))
        self.assertFalse(state['ready'])
        path=path.replace('mirror-0','mirror-2')
        self.assertFalse(w.web('status')['ready'])
        self.assertEqual(len(w.writes),2)

    def test_external_task_and_malformed_inventory(self):
        for contents in ('[{"type":"vzdump","upid":"UPID:other"}]','[{}]','null','not json'):
            with self.subTest(contents=contents),patch.object(z,'run',return_value=contents):
                with self.assertRaises((ValueError,z.Stop)): z.check_tasks()

    def test_disk_occupied_between_gpt_and_replace(self):
        w=self.w
        w.ready()
        def usage(d,*_,**kwargs):
            if d.get('ptuuid')=='fresh-disk': raise z.Stop('holder')
        z.usage.side_effect=usage
        with self.assertRaises(z.Stop): w.apply()
        self.assertEqual(len(w.writes),1)
        self.assertFalse(w.web('status')['ready'])

    def test_gpt_alignment_note_with_clean_summary(self):
        with patch.object(z,'run',return_value='Caution: alignment.\n\nNo problems found. 123 free sectors'):
            z.verify_gpt(B)

    def test_gpt_reject_incomplete_or_corrupt(self):
        for report in ('', 'Found 1 problems!', 'Warning! Corrupt backup GPT\nNo problems found.',
                       'CRC mismatch\nNo problems found.'):
            with self.subTest(report=report),patch.object(z,'run',return_value=report),self.assertRaises(z.Stop):
                z.verify_gpt(B)

    def test_duplicate_gpt_of_source(self):
        w=self.w
        w.ready()
        def hook(*args):
            if args[0]=='blockdev': w.b['ptuuid']=w.a['ptuuid']
        w.hook=hook
        with self.assertRaises(z.Stop): w.apply()
        self.assertEqual(len(w.writes),1)

    def test_failure_after_init_missing_config(self):
        w=self.w
        w.boot_web()
        z.run.side_effect=lambda *a,**kw: '::/EFI/BOOT/BOOTX64.EFI' if a[:3]==('mdir','-i',B+'-part2') else w.command(*a,**kw)
        with self.assertRaises(z.Stop): w.web('boot',**w.action)
        r=w.web('status')
        self.assertFalse(r['ready'])
        self.assertTrue(r['pending'])
        self.assertEqual(len(w.writes),4)

    def test_lost_disk_identity_between_format_and_init(self):
        w=self.w
        w.boot_web()
        def hook(*args):
            if args[0]=='udevadm': w.b['ptuuid']='changed'
        w.hook=hook
        with self.assertRaises(z.Stop): w.web('boot',**w.action)
        self.assertEqual(len(w.writes),3)
        self.assertFalse(w.web('status')['ready'])

    def test_cli_status_creates_no_delegated_proof(self):
        w=self.w
        w.boot_web()
        before=list(z.BASE.glob('*.web'))
        data=z.review('rpool',issue=False)
        self.assertNotIn('proof',data)
        self.assertEqual(before,list(z.BASE.glob('*.web')))

    def test_marker_locked_and_invalidate_old_plan(self):
        w=self.w
        w.arm_web()
        old=os.umask(0o077)
        self.addCleanup(os.umask,old)
        uid=os.geteuid()
        with patch.object(i,'STATE',z.BASE),patch.object(i,'enable'),patch.object(i,'disable'), \
             patch.object(z.ledger,'lab_enabled',side_effect=w.real_lab):
            def command(*args):
                # Only patch the admin check. All files still belong to this unprivileged user.
                with patch.object(i.sys,'argv',['plugin',*args]),patch.object(i.os,'geteuid',side_effect=[0]+[uid]*100):
                    i.main()
            command('enable','--lab-writes')
            self.assertTrue(w.real_lab(z.BASE))
            with self.assertRaises(z.Stop): w.web('apply',**w.intent)
            command('read-only')
            self.assertFalse(w.real_lab(z.BASE))
            command('enable')
            self.assertFalse(w.real_lab(z.BASE))
            self.assertFalse(w.writes)


def injected_failure(phase,count):
    def trial(self):
        w=self.w
        advance=z.ledger.advance
        def fail(r,p,**kw):
            if p==phase:
                with patch.object(os,'fsync',side_effect=OSError('disk full')):
                    return advance(r,p,**kw)
            return advance(r,p,**kw)
        with patch.object(z.ledger,'advance',side_effect=fail),self.assertRaises(OSError):
            w.boot_web()
            w.web('boot',**w.action)
        self.assertEqual(len(w.writes),count)
    return trial


for phase,n in [('PREPARED',0),('GPT_WRITING',0),('GPT_VERIFIED',1),
                ('REPLACE_SUBMITTING',1),('ESP_FORMATTING',2),('ESP_FORMATTED',3),('BOOT_INITIALIZING',3)]:
    setattr(Recovery,'test_fsync_failure_'+phase.lower(),injected_failure(phase,n))
