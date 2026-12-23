"""One durable journal per operation. Caller serializes transitions with the node lock."""
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import tempfile
import time

ROOT = Path('/var/lib/disk-replace-wizard')
VERSION = 2
TERMINAL = {'COMPLETE', 'CANCELLED','BOOT_VERIFIED'}
EDGES = {
    'PREPARED': {'GPT_WRITING','REPLACE_SUBMITTING','CANCELLED'},
    'GPT_WRITING': {'GPT_VERIFIED','CANCELLED'},
    'GPT_VERIFIED': {'REPLACE_SUBMITTING'},
    'REPLACE_SUBMITTING': {'RESILVERING','ZFS_VERIFIED','GPT_VERIFIED','CANCELLED'},
    'RESILVERING': {'ZFS_VERIFIED'},
    'ZFS_VERIFIED': {'BOOT_PENDING','COMPLETE'},
    'BOOT_PENDING': {'ESP_FORMATTING'},
    'ESP_FORMATTING': {'ESP_FORMATTED','BOOT_PENDING'},
    'ESP_FORMATTED': {'BOOT_INITIALIZING'},
    'BOOT_INITIALIZING': {'BOOT_INITIALIZING','COMPLETE','ESP_FORMATTED','BOOT_VERIFIED'},
    'BOOT_VERIFIED': {'COMPLETE'},
}

for _stage in EDGES:
    EDGES[_stage].add('CLOSED_AFTER_REVIEW')
TERMINAL.add('CLOSED_AFTER_REVIEW')

class JournalError(RuntimeError):
    pass

def require(condition):
    if not condition:
        raise JournalError('Operation journal inconsistent or unavailable. Manual review required.')

def validate(path, directory=False):
    st = path.lstat()
    require(st.st_uid == os.geteuid() and st.st_mode & 0o077 == 0)
    require(stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode) and st.st_nlink == 1)

def sync_dir(folder):
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)

def encode(data):
    return json.dumps(data, sort_keys=True, separators=(',',':'), allow_nan=False).encode()

def atomic(path, data):
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.pending-', delete=False) as out:
            tmp = Path(out.name)
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
        sync_dir(path.parent)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)

def initialize():
    if not ROOT.exists():
        ROOT.mkdir(mode=0o700)
        sync_dir(ROOT.parent)
    validate(ROOT,True)
    if not any(ROOT.iterdir()):
        atomic(ROOT/'schema', b'1\n')
    check_root()

def check_root():
    validate(ROOT, True)
    validate(ROOT/'schema')
    require((ROOT/'schema').read_bytes() == b'1\n')

def path_for(operation):
    require(isinstance(operation,str) and re.fullmatch('[a-f0-9]{32}', operation))
    return ROOT/(operation+'.json')

def read(operation):
    check_root()
    path = path_for(operation)
    validate(path)
    try:
        envelope = json.loads(path.read_bytes())
        record = envelope['record']
        require(hashlib.sha256(encode(record)).hexdigest() == envelope['digest'])
        require(record['id']==operation and record['version'] in (1,VERSION))
        require(record['snapshot']['fixed']['profile'] in ('boot','data'))
        require(record['snapshot']['fixed']['topology']['pool'])
        require(isinstance(record['facts'],dict) and isinstance(record['events'],list))
        last = None
        for seq,event in enumerate(record['events'],1):
            require(event['seq']==seq and (event['phase']=='PREPARED' if not last else
                    event['phase'] in EDGES.get(last, ())))
            require(type(event['at']) is int and type(event['pid']) is int and isinstance(event['worker'],str))
            if 'execution' in event:
                state=event['execution']
                require(event['phase'] in WRITING and state in ('STARTED','EXITED','UNKNOWN'))
                require(type(event['writer']) is int and event['writer']>0)
                require(type(event['exitCode']) is int if state=='EXITED' else event['exitCode'] is None)
            if record['version']==VERSION:
                phase=event['phase']
                profile=record['snapshot']['fixed']['profile']
                facts=record['facts']
                require(phase!=last)
                if phase=='BOOT_VERIFIED':
                    require(profile=='boot' and facts['verified_session'] and
                            facts['esp_uuid'] in facts['evidence']['files'] and
                            set(facts['evidence']['files'])==set(facts['evidence']['platform']))
                if phase=='CLOSED_AFTER_REVIEW':
                    require(last and facts['review']['result'] in ('original','replaced') and
                            facts['review']['operator']=='root@pam' and facts['review']['session']!=record['snapshot']['fixed']['boot_id'])
                if phase=='COMPLETE':
                    require((profile=='data' and last=='ZFS_VERIFIED') or
                            (profile=='boot' and last=='BOOT_VERIFIED' and facts['operator_session']
                             and facts['operator_session']!=facts['verified_session']))
            last=event['phase']
        require(last and last==record['phase'])
        return record
    except (ValueError,TypeError,KeyError,IndexError) as err:
        raise JournalError('Invalid operation journal') from err

def records():
    check_root()
    for path in ROOT.iterdir():
        if path.name in ('schema','active','apt-detached','detached','installing') or path.name.startswith('.pending-'):
            continue
        require(path.suffix=='.json')
        yield read(path.stem)

def active():
    pending=[r for r in records() if r['phase'] not in TERMINAL]
    require(len(pending)<=1)
    marker=ROOT/'active'
    if marker.is_symlink() or marker.exists():
        validate(marker)
        pinned=read(marker.read_text(encoding='ascii').strip())
        # Terminal records remain pinned until a subsequent operation starts.
        if pinned['phase'] not in TERMINAL:
            require(pending and pending[0]['id']==pinned['id'])
    if pending and pending[0]['phase']!='PREPARED':
        require(marker.exists() and pending[0]['id']==pinned['id'])
    return pending[0] if pending else None

def writer_idle(record):
    # The transient service may survive the UI worker. Never trust a stale PID.
    unit=record['events'][-1].get('unit')
    if not unit:
        return
    require(unit=='drw-'+record['id']+'-'+str(len(record['events']))+'.service')
    import subprocess
    try:
        state=subprocess.run(['/usr/bin/systemctl','show',unit,'--property=ActiveState','--value'],
            check=True,stdout=subprocess.PIPE,text=True,timeout=10).stdout.strip()
    except (OSError,subprocess.SubprocessError) as e:
        raise JournalError('Writer state unavailable') from e
    require(state in ('inactive','failed'))
    require(not Path('/sys/fs/cgroup/system.slice',unit).exists())


def bind_unit(record):
    require(record==read(record['id']) and record['phase'] in WRITING)
    event=record['events'][-1]
    require('unit' not in event and 'execution' not in event)
    unit='drw-'+record['id']+'-'+str(len(record['events']))+'.service'
    _persist(record,dict(record,events=record['events'][:-1]+[dict(event,unit=unit)]))
    return unit


WRITING={'GPT_WRITING','REPLACE_SUBMITTING','ESP_FORMATTING','BOOT_INITIALIZING'}


def _persist(record, updated):
    body=encode(updated)
    atomic(path_for(record['id']),encode(dict(record=updated,digest=hashlib.sha256(body).hexdigest())))
    require(read(updated['id'])==updated)
    record.update(updated)


def process(record, state, pid=None, code=None):
    """Update the current intent without changing its sequence or authorizing a retry."""
    require(read(record['id'])==record and record['phase'] in WRITING)
    event=record['events'][-1]
    require((state=='STARTED' and 'execution' not in event) or
            (event.get('execution')=='STARTED' and event['writer']==pid and
             state in ('EXITED','UNKNOWN')))
    require(type(pid) is int and pid>0 and (type(code) is int if state=='EXITED' else code is None))
    event=dict(event,execution=state,writer=pid,exitCode=code)
    _persist(record,dict(record,events=record['events'][:-1]+[event]))


def advance(record, phase, worker=None, **facts):
    check_root()
    path=path_for(record['id'])
    if record['events']:
        require(read(record['id'])==record and phase in EDGES.get(record['phase'],()))
    else:
        require(phase=='PREPARED' and not path.exists() and active() is None)
    event=dict(seq=len(record['events'])+1,phase=phase,at=int(time.time()),pid=os.getpid(),
               worker=record.get('worker','') if worker is None else worker)
    if record['events']:
        # Read historical v1 journals, including old init retries. Never append
        # a second submission unless the previous attempt was proven unsubmitted.
        if phase in WRITING:
            for index,prior in enumerate(record['events']):
                if prior['phase']==phase:
                    require('execution' not in prior and index+1<len(record['events'])
                            and record['events'][index+1].get('refusal')==phase)
        if phase=='BOOT_VERIFIED':
            require(record['snapshot']['fixed']['profile']=='boot' and facts.get('verified_session')
                    and facts.get('evidence',{}).get('files') and facts['evidence'].get('platform'))
        if phase=='COMPLETE':
            profile=record['snapshot']['fixed']['profile']
            require((profile,record['phase']) in (('data','ZFS_VERIFIED'),('boot','BOOT_VERIFIED')))
            if profile=='boot':
                require(facts.get('operator_session') and facts['operator_session']!=record['facts']['verified_session'])
        previous=record['events'][-1]
        if phase=='CLOSED_AFTER_REVIEW':
            require(facts.get('review',{}).get('operator')=='root@pam')
        elif previous.get('execution')=='EXITED':
            require(previous['exitCode']==0 or
                    (phase=='BOOT_VERIFIED' and facts.get('reviewed_exit')==previous['exitCode']))
        if record['phase'] in WRITING and phase in ('CANCELLED','GPT_VERIFIED','BOOT_PENDING','ESP_FORMATTED'):
            if (record['phase'],phase) not in (('GPT_WRITING','GPT_VERIFIED'),('ESP_FORMATTING','ESP_FORMATTED')):
                require('refused_before_submission' in facts)
    if 'refused_before_submission' in facts:
        require(facts['refused_before_submission']==record['phase'] and 'execution' not in previous)
        require(phase==('CANCELLED' if record['events'][-2]['phase']=='PREPARED' else record['events'][-2]['phase']))
        event['refusal']=facts['refused_before_submission']
        event['reason']=facts.get('refusal_reason','VALIDATION')
    updated=dict(record,worker=event['worker'],phase=phase,events=record['events']+[event],facts=record['facts']|facts)
    _persist(record,updated)

def renew(record,evidence,versions,session):
    require(read(record['id'])==record and record['phase']=='BOOT_VERIFIED' and active() is None)
    old=record['facts']
    history=old.get('renewals',[])+[dict(at=int(time.time()),operator='root@pam',
        evidence=old['evidence'],session=old['verified_session'],baseline=old['baseline'],
        versions=old.get('versions',record['snapshot']['fixed']['boot']['versions']))]
    peer={key:{u:values[u] for u in old['baseline']['files']} for key,values in evidence.items()}
    updated=dict(old,verified_session=session,versions=versions,baseline=peer,evidence=evidence,renewals=history)
    _persist(record,dict(record,facts=updated))


def start(snapshot,worker=''):
    # Do not persist runtime credentials, requests or confirmation proofs.
    copied=json.loads(encode({k:snapshot[k] for k in ('fixed','sourceInfo','targetInfo','lang','channel') if k in snapshot}))
    record=dict(id=secrets.token_hex(16),version=VERSION,snapshot=copied,events=[],facts={},worker=worker)
    advance(record,'PREPARED')
    atomic(ROOT/'active',(record['id']+'\n').encode())
    require(active()==record)
    return record

def lab_enabled(base):
    marker=base/'lab-writes'
    if not marker.exists():
        return False
    validate(marker)
    return marker.read_bytes()==b'v1.1.0-beta\n'
