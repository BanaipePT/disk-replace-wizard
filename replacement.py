#!/usr/bin/python3 -I
"""Disk Replace Wizard • Substituição assistida. Apenas Python standard, sem servidor próprio."""
import argparse
import contextlib
import errno
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import select
import socket
import stat
import subprocess
import sys
import syslog
import tempfile
import time
sys.dont_write_bytecode=True
sys.path.insert(0,str(Path(__file__).resolve().parent))
import drw_ledger as ledger
import boot_safety
import writer_guard


BASE = Path('/run/disk-replace-wizard')
PREFIX = '/dev/disk/by-id/'
PORT = '/dev/disk/by-path/'
PORT_ID = r'(?:pci|platform|acpi|ccw|virtio)-[a-zA-Z0-9_.:+-]{2,200}'
POOL = r'[a-zA-Z][a-zA-Z0-9_.-]{0,62}'
ID = r'(?:ata|scsi|wwn|nvme|virtio)-[a-zA-Z0-9_.:+-]{2,200}'
FAILED = {'REMOVED', 'UNAVAIL', 'FAULTED', 'OFFLINE'}
ENV = {'LC_ALL': 'C', 'PATH': '/usr/sbin:/usr/bin:/sbin:/bin', 'HOME': '/root'}
NODE = socket.gethostname().split('.')[0]
TTL = 600
HELD=set()
WORKER=''
TEXT=json.loads(Path(__file__).resolve().with_name('locales.json').read_text(encoding='utf8'))
LANG='en'


def locale(value):
    v=str(value).strip().lower().replace('-','_').split('.')[0]
    shortened={'uk':'ukr','el':'el_GR','zh':'zh_CN','no':'nb','iw':'he'}
    if v in ('zh_hk','zh_hant','zh_hant_tw'):
        return 'zh_TW'
    for k in TEXT:
        if v==k.lower():
            return k
    v=v.split('_')[0]
    return v if v in TEXT else shortened.get(v,'en')


def language(v):
    global LANG
    LANG=locale(v)


def default_locale():
    config=Path('/etc/pve/datacenter.cfg')
    if config.exists():
        m=re.search(r'(?m)^language:\s*([a-zA-Z_-]+)',config.read_text())
        if m:
            return locale(m[1])
    return 'en'


def tr(k):
    return TEXT[LANG][k]


def diagnostic(message):
    # Give operators a correlation code without logging raw command output.
    categories=[
        ('só de leitura','readonly'),
        ('expirado|já utilizado|inexistente','expired'),
        ('pequeno|setores|tamanho','size'),
        ('em curso|suspensa|outra operação','busy'),
        ('autorização|terminal local','arm'),
        ('montado|assinatura|protegida|dependência|referência|aberto|já pertence|membro de uma pool','protected'),
        ('alterad|mudou|diferente|divergente|trocad|reconectado|desatualizada','changed'),
        ('série|serial|wwn','serial'),
        ('cancelado','cancel'),
        ('elegíveis','empty'),
        ('confirma|identificador|inválid','invalid'),
        ('topologia|perfil|configura|GPT|ESP|GRUB|mirror|pool|arranque|hierarquia|by-id','unsupported')]
    category=next((k for pattern,k in categories if re.search(pattern,message,re.I)),'error')
    suffix=' ['+hashlib.sha256(message.encode()).hexdigest()[:8]+']'
    return tr(category)+suffix+' · '+tr('check')



class Stop(Exception):
    pass


def check(ok, why):
    if not ok:
        raise Stop(why)


def valid(pattern, value):
    check(isinstance(value, str) and re.fullmatch(pattern, value), 'Identificador inválido.')
    return value


SAMPLE_SECONDS=5
STALL_SECONDS=120


class NotLaunched(Stop):
    """The OS refused to start the writer."""


PROC=Path('/proc')


def process_identity(folder):
    fields=(folder/'stat').read_text().rsplit(')',1)[1].split()
    return int(fields[1]),int(fields[19])  # parent and start time in clock ticks


def process_sample(pid,parent=None,tree=True):
    folder=PROC/str(pid)
    identity=process_identity(folder)
    if parent is not None and identity[0]!=parent:
        raise ValueError('Parent changed')
    fields=dict(line.split(': ',1) for line in (folder/'io').read_text().splitlines())
    values=tuple(int(fields[k]) for k in ('read_bytes','write_bytes','rchar','wchar'))
    children=set()
    if tree:
        for thread in (folder/'task').iterdir():
            children.update(map(int,(thread/'children').read_text().split()))
    if identity!=process_identity(folder):
        raise ValueError('Process changed')
    return (identity[1],*values),children


SAMPLE_ERRORS=(OSError,ValueError,KeyError,IndexError)


def io_counters(pid):
    # Collect each live process once. Compare samples without summing child totals.
    queue=[(pid,None)]
    observed={}
    try:
        while queue:
            current,parent=queue.pop()
            if current in observed:
                continue
            if len(observed)>=256:
                return None
            observed[current],children=process_sample(current,parent)
            queue.extend((child,current) for child in children)
        return observed
    except SAMPLE_ERRORS:
        return None


def worker_state(upid):
    # Proxmox encodes both PID and /proc starttime as hexadecimal in a UPID.
    try:
        _,node,pid,start,*_=upid.split(':')
        if node==NODE and re.fullmatch('[a-fA-F0-9]{1,16}',pid):
            fields=(PROC/str(int(pid,16))/'stat').read_text().rsplit(')',1)[1].split()
            if int(fields[19])==int(start,16) and fields[0] not in ('X','Z'):
                return 'RUNNING'
    except (ValueError,IndexError,OSError):
        pass
    return 'UNKNOWN'


def zfs_sample(pool):
    # A single read-only observer. Never signal the writer or infer success from a scan.
    try:
        p=subprocess.run(['zpool','status','-P',pool],env=ENV,stdin=subprocess.DEVNULL,
                         capture_output=True,timeout=2,encoding='utf8',errors='replace')
        if p.returncode==0 and re.search(r'(?m)^\s*pool:\s+'+re.escape(pool)+r'\s*$',p.stdout):
            return p.stdout.strip()[:16384]
    except (OSError,subprocess.TimeoutExpired):
        pass
    return ''


def watch_file(operation):
    return BASE/(valid(r'[0-9a-f]{32}',operation)+'.watch')


def monitor_process(proc,watch):
    """Observe process tree I/O without signalling, retrying or killing the writer."""
    operation,sequence=watch[:2]
    record=watch[2] if len(watch)>2 else None
    path=watch_file(operation)
    counters=None
    writer=None
    last=None
    initial=started=time.monotonic()
    while True:
        now=time.monotonic()
        observed=int(time.time())
        sample=io_counters(proc.pid)
        # Parent-only I/O is useful evidence on kernels without task/children.
        # It cannot establish that the tree is idle or that the write succeeded.
        if sample is None:
            try:
                current,_=process_sample(proc.pid,tree=False)
            except SAMPLE_ERRORS:
                current=None
            if writer and current and writer[0]==current[0] and writer!=current:
                last=observed
            writer=current
        else:
            writer=None
        if sample is None or counters is None:
            started=now
        elif sample!=counters:
            last=observed
            started=now
        counters=sample
        state='UNKNOWN' if sample is None else 'STALLED' if now-started>=STALL_SECONDS else 'RUNNING'
        data=dict(sequence=sequence,process=proc.pid,monitor=state,lastActivity=last,sampledAt=observed,
                  idleSeconds=max(0,int(now-started)),sampleClock=now)
        if sample is None:
            data['ioScope']='PID' if writer else 'UNKNOWN'
        if record and now-initial>=SAMPLE_SECONDS and record['phase']=='REPLACE_SUBMITTING':
            data['zfs']=zfs_sample(record['snapshot']['fixed']['topology']['pool'])
        try:
            ledger.atomic(path,ledger.encode(data))
        except OSError:
            # Telemetry is optional once submitted. The durable intent remains.
            pass
        try:
            return proc.communicate(timeout=SAMPLE_SECONDS)
        except subprocess.TimeoutExpired:
            continue


def watch_status(r):
    try:
        path=watch_file(r['id'])
        ledger.validate(path)
        item=json.loads(path.read_bytes())
        if item['sequence']==len(r['events']) and 0<=time.monotonic()-item['sampleClock']<=3*SAMPLE_SECONDS:
            return {k:item[k] for k in ('process','monitor','lastActivity','sampledAt','idleSeconds')} | dict(zfs=item.get('zfs',''),ioScope=item.get('ioScope',''))
    except (OSError,ValueError,KeyError,TypeError,ledger.JournalError):
        pass
    return dict(monitor='UNKNOWN')


def writer_command(r,args):
    f=current_fixed(r)
    guard(f)
    phase=r['phase']
    target=f['destination']
    path=target
    if phase=='REPLACE_SUBMITTING':
        path+=('-part3' if f['profile']=='boot' else '')
        check(args==('zpool','replace',f['topology']['pool'],f['topology']['old']['guid'],path),'ZFS divergente.')
    elif phase=='GPT_WRITING':
        check(args[0]=='sgdisk' and args[-1]==path,'GPT divergente.')
    else:
        path+='-part2'
        expected={'BOOT_INITIALIZING':'init','ESP_FORMATTING':'format'}[phase]
        check(args[:3]==('proxmox-boot-tool',expected,path),'ESP divergente.')
    disk=next(d for d in ls() if d['kname']==f['device']['kname'])
    check(identity(disk)==f['device'],'Disco alterado.')
    part=None
    if path!=target:
        idx=int(path[-1])-1
        part=sorted(disk['children'],key=lambda x:x['start'])[idx]
        check(part['partuuid']==f['newparts'][idx] and os.path.realpath(path)=='/dev/'+part['kname'],
              'Partição alterada.')
    devices=[writer_guard.capture(path,f['device'],part)]
    if phase=='BOOT_INITIALIZING':
        devices.append(writer_guard.capture(target,f['device']))
        devices.extend(r['facts']['esp_scope'])
    healthy_bindings(f)
    check_tasks()
    lab_required()
    return writer_guard.service(ledger.bind_unit(r),devices,args)


def run(*args,write=False,watch=None):
    opts=dict(stdin=subprocess.DEVNULL,encoding='utf8',errors='replace',env=ENV)
    if write:
        check(watch and len(watch)==3,'Registo de operação em falta.')
        args=writer_command(watch[2],args)
        try:
            proc=subprocess.Popen(args,stdout=subprocess.PIPE,stderr=subprocess.PIPE,pass_fds=tuple(HELD),**opts)
        except OSError as exc:
            if exc.errno in (errno.ENOENT,errno.EACCES,errno.ENOEXEC,errno.EAGAIN,errno.ENOMEM,errno.E2BIG,
                             errno.EMFILE,errno.ENFILE):
                raise NotLaunched(f'{args[0]} não iniciou (errno {exc.errno}).') from exc
            raise
        record=watch[2] if len(watch)>2 else None
        try:
            if record:
                ledger.process(record,'STARTED',proc.pid)
        except Exception:
            # Even if the journal is unavailable, drain and wait for the real writer.
            proc.communicate()
            raise
        try:
            stdout,stderr=monitor_process(proc,watch)
        except Exception:
            if record:
                ledger.process(record,'UNKNOWN',proc.pid)
            raise
        if record:
            ledger.process(record,'EXITED',proc.pid,proc.returncode)
        p=subprocess.CompletedProcess(args,proc.returncode,stdout,stderr)
        try:
            watch_file(watch[0]).unlink(missing_ok=True)
        except OSError:
            pass
    else:
        p=subprocess.run(args,capture_output=True,timeout=25,**opts)
    check(p.returncode == 0, f'{args[0]} ({p.returncode}) ' + (p.stderr or p.stdout)[-800:])
    if args==('proxmox-boot-tool','status') or args[:2]==('sgdisk','--verify'):
        return (p.stdout+'\n'+p.stderr).strip()
    return p.stdout.strip()


def audit(msg):
    syslog.syslog(syslog.LOG_NOTICE, 'disk-replace-wizard ' + json.dumps(msg, ensure_ascii=True))


def rows(status,transient=False):
    check('config:' in status and 'errors:' in status, 'Formato de zpool status desconhecido.')
    check('errors: No known data errors' in status, 'Pool com erros de dados.')
    if transient:
        check(re.search(r'resilver in progress|resilvering|^\s*replacing-[0-9]+\s',status,re.I|re.M) and not re.search(
            r'scrub in progress|repairing|paused|rebuilding|expanding|removal in progress',status,re.I),'Reconstrução divergente.')
    check(transient or not re.search(r'in progress|resilvering|repairing|paused|rebuilding|expanding', status, re.I),
          'Operação ZFS em curso ou suspensa.')
    out = []
    for line in status.split('config:', 1)[1].split('errors:', 1)[0].expandtabs().splitlines():
        bits = line.split()
        if not bits or bits[0] == 'NAME':
            continue
        check(len(bits) >= 5 and bits[2:5] == ['0'] * 3, 'Topologia especial ou contadores de erro. Rever manualmente.')
        out.append((len(line) - len(line.lstrip()), bits[0], bits[1]))
    check(len(out) >= 4, 'Sem redundância reconhecida.')
    return out


def topology(pool):
    valid(POOL, pool)
    a = rows(run('zpool', 'status', '-P', pool))
    b = rows(run('zpool', 'status', '-g', pool))
    check(a == rows(run('zpool', 'status', '-P', pool)) and b == rows(run('zpool','status','-g',pool)) and len(a) == len(b),
          'A topologia mudou.')
    check(a[0][1:] == (pool, 'DEGRADED'), 'Só pools DEGRADED.')
    check(len({x[1] for x in b[1:]}) == len(b)-1, 'GUIDs repetidos.')
    groups = []
    for i, (indent, name, state) in enumerate(a):
        check((indent, state) == (b[i][0], b[i][2]), 'GUID e estado divergentes.')
        if i == 0:
            continue
        guid = valid(r'[1-9][0-9]{0,19}', b[i][1])
        if indent == a[0][0]+2:
            valid(r'(mirror|raidz[123])-[0-9]+', name)
            groups.append(dict(name=name, state=state, guid=guid, leaves=[]))
        else:
            check(groups and indent == a[0][0]+4, 'Hierarquia ZFS não suportada.')
            check(state in FAILED | {'ONLINE'}, 'Estado desconhecido.')
            check(stable(name) or (state in FAILED and name==guid),'Caminho ZFS ou GUID inválido.')
            groups[-1]['leaves'].append(dict(path=name, guid=guid, state=state))
    check(all(len(g['leaves']) >= 2 for g in groups), 'Grupo incompleto.')
    leaves = [d for g in groups for d in g['leaves']]
    check(len({d['path'] for d in leaves}) == len(leaves), 'Membros repetidos.')
    lost = [d for d in leaves if d['state'] in FAILED]
    check(len(lost) == 1, 'É necessário exatamente um membro em falha.')
    g = next(g for g in groups if lost[0] in g['leaves'])
    check(g['state'] == 'DEGRADED' and all(x['state']=='ONLINE' for x in groups if x!=g),
          'Estado do grupo inconsistente.')
    return dict(pool=pool, guid=valid(r'[1-9][0-9]{0,19}', run('zpool','get','-Ho','value','guid',pool)),
                groups=groups, old=lost[0], peers=[x for x in g['leaves'] if x != lost[0]])


def ls():
    cols = 'KNAME,TYPE,MAJ:MIN,SIZE,MODEL,SERIAL,WWN,VENDOR,REV,TRAN,HCTL,ROTA,LOG-SEC,PHY-SEC,RO,RM,MOUNTPOINTS,FSTYPE,LABEL,UUID,PARTUUID,PARTTYPE,PTTYPE,PTUUID,START'
    return json.loads(run('lsblk','--tree=KNAME','-J','-b','-o',cols))['blockdevices']


def desc(d):
    yield d
    for c in d.get('children', []):
        yield from desc(c)


def paths(d):
    return {'/dev/'+x['kname'] for x in desc(d)}


def stable(name):
    return ((name.startswith(PREFIX) and re.fullmatch(ID,name[len(PREFIX):])) or
            (name.startswith(PORT) and re.fullmatch(PORT_ID,name[len(PORT):])))


def aliases():
    return {str(p):os.path.realpath(p) for root in (PREFIX,PORT) for p in Path(root).glob('*') if p.is_symlink()}


def known(value):
    v=str(value or '').strip().lower()
    return bool(v and v not in ('unknown','none','null','n/a','-','not specified') and v.removeprefix('0x').strip('0'))


def identifier(d,link):
    if known(d.get('serial')):
        return 'serial',valid(r'[A-Za-z0-9_.:+-]{3,100}',d['serial'])
    if known(d.get('wwn')):
        return 'WWN',valid(r'[A-Za-z0-9_.:+-]{6,120}',d['wwn'])
    check(stable(link),'Identificador persistente em falta.')
    base=link.split('/')[-1]
    check(link.startswith(PORT) or base.startswith(('scsi-','wwn-','nvme-eui.','nvme-uuid.')),
          'Identificador físico indisponível.')
    return ('by-path' if link.startswith(PORT) else 'by-id'),base


def label(kind):
    return tr('serial') if kind=='serial' else kind


def disk_details(d,links):
    def text(v):
        return re.sub(r'[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]', '?',str(v))[:256] if v is not None else '—'
    fields=[('Linux','/dev/'+d['kname']),('Model',text(d.get('model'))),('Vendor',text(d.get('vendor'))),
        ('FW',text(d.get('rev'))),(tr('serial'),text(d.get('serial')) if known(d.get('serial')) else '—'),
        ('WWN',text(d.get('wwn')) if known(d.get('wwn')) else '—'),('GiB',f"{d['size']/2**30:.2f}"),
        ('LOG / PHY',f"{d['log-sec']} / {d['phy-sec']} B"),('Bus / HCTL',text(d.get('tran'))+' / '+text(d.get('hctl'))),
        ('MAJ:MIN',d['maj:min']),('diskseq',identity(d)['diskseq']),('PT',text(d.get('pttype')))]
    fields.extend((path.split('/')[-2],path) for path,target in sorted(links.items()) if target=='/dev/'+d['kname'])
    for part in d.get('children',[]):
        fields.append(('/dev/'+part['kname'],f"{part['size']/2**20:.2f} MiB · "+text(part.get('fstype') or part.get('parttype'))+' · '+text(part.get('label'))))
        if part.get('partuuid'):
            fields.append(('PARTUUID',text(part['partuuid'])))
    return fields


def protected(f):
    members=dict(f.get('siblings',{}))
    members.update({m['path']:d for m,d in zip(f['topology']['peers'],f['source'])})
    return members


def protected_ids(f):
    return [identifier(d,path.removesuffix('-part3'))[1] for path,d in protected(f).items()]


def protected_view(f):
    members=protected(f)
    return [f"{g['name']} · {m['path']} · {members[m['path']]['serial'] or '—'} · WWN {members[m['path']]['wwn'] or '—'}"
            for g in f['topology']['groups'] for m in g['leaves'] if m['path'] in members]


def binding(d,path,links):
    resolved=links.get(path)
    matches=[p for p in desc(d) if '/dev/'+p['kname']==resolved]
    check(len(matches)==1,'Partição protegida ambígua.')
    part=matches[0]
    if part is not d:
        check(part['type']=='part' and part.get('partuuid') and d.get('ptuuid'),'GPT incompleta.')
    return [d.get('ptuuid'),part.get('partuuid'),part.get('start'),part['size'],part.get('parttype'),
            part.get('uuid'),part.get('fstype')]


def check_binding(f,d,path,links):
    current=binding(d,path,links)
    if 'bindings' not in f and f['profile']=='boot':
        # Read-only migration of a boot receipt created by v1.0.
        check(path==f['topology']['peers'][0]['path'] and current[0]==f['source_ptuuid']
              and current[1]==f['source_parts'][2] and current[2:5]==f['source_gpt'][2]
              and current[6]=='zfs_member','Histórico de origem incompatível.')
        return
    check(f.get('bindings',{}).get(path)==current,'Partição protegida alterada.')


def same_origin(f,disks,links):
    t=f['topology']
    old=f['origin']
    current=old_identity(t,disks,links)
    if current==old:
        return
    # After replace, disappearance of the failed member is expected. Its
    # historical identifier remains the confirmation, never a new write target.
    before=old.get('identity') or old.get('occupant')
    now=current.get('identity') or current.get('occupant')
    check(before and any(known(before.get(k)) for k in ('serial','wwn')),'Origem divergente.')
    if now:
        check(old['kind']==current['kind'] and old['serial']==current['serial'] and
              all(now[k]==v for k,v in before.items() if k not in ('kname','diskseq','maj:min')),
              'Identidade da origem alterada.')
    else:
        check(not any(known(before.get(k)) and str(d.get(k)).casefold()==str(before[k]).casefold()
                      for d in disks for k in ('serial','wwn')),'Origem remapeada.')



def identity(d):
    # diskseq is allocated per attachment, even when the kernel reuses a name.
    return {k:d[k] for k in ('kname','maj:min','model','size','serial','wwn','log-sec','phy-sec')} | {
        'diskseq':valid(r'[1-9][0-9]*', Path('/sys/class/block',d['kname'],'diskseq').read_text().strip())}


def display(d,reference=None):
    model=re.sub(r'[^ -~]', '?', str(d['model']))
    return f"{reference or d['serial'] or d['wwn'] or '—'} · {model} · {d['size']/2**30:.1f} GiB · /dev/{d['kname']}"


def checkid(d, disks):
    valid(r'(sd[a-z]+|nvme[0-9]+n[0-9]+|vd[a-z]+)', d['kname'])
    check(d['type']=='disk' and d['log-sec'] and d['phy-sec'], 'Sem geometria.')
    for field in ('serial','wwn'):
        if known(d.get(field)):
            valid(r'[A-Za-z0-9_.:+-]{3,120}',d[field])
            check(sum(str(x.get(field)).casefold()==d[field].casefold() for x in disks if x['type']=='disk')==1,
                  'Série ou WWN duplicado.')


def key(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True).encode()).hexdigest()


def old_identity(t,disks,links):
    # A missing drive cannot be queried. Only split a saved ATA ID if a
    # surviving device proves the exact model prefix, including underscores.
    leaf=t['old']['path']
    base=re.sub(r'-part[0-9]+$','',leaf)
    refs={links[k] for k in (base,leaf) if k in links}
    owners=[x for x in disks if x['type']=='disk' and refs & paths(x)]
    if refs:
        check(len(owners)==1 and refs <= paths(owners[0]),'Série de origem ambígua.')
        d=owners[0]
        checkid(d,disks)
        healthy=[member['path'] for group in t['groups'] for member in group['leaves']
                 if member['state']=='ONLINE']
        check(not any(links.get(name) in paths(d) for name in healthy),
              'Origem coincide com um membro saudável.')
        # A port locates a bay, not the failed member. Record the current
        # occupant separately so even a change between plan and apply is seen.
        if base.startswith(PREFIX+'ata-') and known(d['serial']):
            check(base.endswith('_'+d['serial']),'Série de origem divergente.')
            return dict(serial=identifier(d,base)[1],kind='serial',via='lsblk',identity=identity(d))
        if base.startswith(PREFIX+'wwn-') and known(d['wwn']):
            check(base.casefold()==(PREFIX+'wwn-'+d['wwn']).casefold(),'WWN de origem divergente.')
            return dict(serial=valid(r'[A-Za-z0-9_.:+-]{6,120}',d['wwn']),
                        kind='WWN',via='lsblk',identity=identity(d))
        return dict(serial=t['old']['guid'],kind='ZFS GUID',via='ZFS',occupant=identity(d))
    candidates=set()
    for peer in t['peers']:
        peerid=re.sub(r'-part[0-9]+$','',peer['path'])
        for d in disks:
            if d['type']!='disk' or links.get(peerid)!='/dev/'+d['kname'] or not d.get('serial'):
                continue
            prefix=peerid.removesuffix(d['serial'])
            if (prefix.startswith(PREFIX+'ata-') and prefix.endswith('_') and
                prefix!=peerid and base.startswith(prefix)):
                candidates.add(base[len(prefix):])
    check(len(candidates)<=1,'Série ambígua no by-id.')
    if not candidates or not known(next(iter(candidates))) or '_' in next(iter(candidates)):
        return dict(serial=t['old']['guid'],kind='ZFS GUID',via='ZFS')
    sn=valid(r'[A-Za-z0-9.:+-]{3,100}',candidates.pop())
    check(sn.lower() not in ('unknown','none','null') and sn.strip('0'),'Série de origem inválida.')
    check(not any(str(d.get('serial')).casefold()==sn.casefold() for d in disks),'Série antiga presente noutro disco.')
    return dict(serial=sn,kind='serial',via='ZFS by-id')


def distinct_roles(origin,target,peers):
    owners=[origin[k] for k in ('identity','occupant') if k in origin]
    members=[target,*peers,*owners]
    for field in ('kname','maj:min','serial','wwn'):
        values=[str(d[field]).casefold() for d in members if known(d.get(field))]
        check(len(values)==len(set(values)),'Identidades de disco sobrepostas.')


def inventory(pool, leaf):
    t = topology(pool)
    check(t['old']['path'] == leaf, 'O membro selecionado não corresponde à falha atual.')
    disks, links = ls(), aliases()
    origin=old_identity(t,disks,links)
    choices = []
    for d in disks:
        if d['type']!='disk' or d['ro'] or d['rm']:
            continue
        names = sorted(n for n,v in links.items() if v=='/dev/'+d['kname'] and stable(n))
        if not names or any(x.get('fstype') in ('zfs_member','LVM2_member','linux_raid_member','swap','crypto_LUKS')
                            or any(x.get('mountpoints') or []) for x in desc(d)):
            continue
        try:
            checkid(d, disks)
            distinct_roles(origin,d,[])
            if any(links.get(m['path']) in paths(d) for group in t['groups'] for m in group['leaves']):
                continue
            for name in names:
                try:
                    kind,ref=identifier(d,name)
                except Stop:
                    continue
                if ref.casefold()!=origin['serial'].casefold():
                    choices.append(dict(path=name,kind=kind,serial=ref,wwn=d['wwn'],text=display(d,ref),
                                        details=disk_details(d,links),tag=key(d | identity(d))))
                    break
        except Stop:
            continue
    info=[('ZFS',pool),('GUID',t['old']['guid']),('ZFS',t['old']['state']),('VDEV',leaf),
          (label(origin['kind']),origin['serial']),('ID',origin['via'])]
    if 'identity' in origin:
        info+=disk_details(next(x for x in disks if x['kname']==origin['identity']['kname']),links)
    elif 'occupant' in origin:
        info+=[(tr('occupant'),leaf)]
        info+=disk_details(next(x for x in disks if x['kname']==origin['occupant']['kname']),links)
    else:
        info+=[('Linux','—'),('WWN','—')]
    return dict(node=NODE,pool=pool,old=leaf,state=t['old']['state'],origin=origin,details=info,
                tag=key([t,origin]),choices=choices,lang=LANG)


def usage(d, links, esp=False):
    names = paths(d)
    ids = {n for n,real in links.items() if real in names}
    ids.update(names)
    for x in desc(d):
        check(x['type'] in ('disk','part') and not x['ro'] and not x['rm'] and
              not any(x.get('mountpoints') or []), 'Montado, removível, protegido ou com dependências.')
        check(not any(Path('/sys/class/block',x['kname'],'holders').iterdir()), 'Dispositivo com dependências.')
        check(x.get('fstype') in ((None,'','vfat') if esp else (None,'','ufs')), 'Assinatura protegida ou desconhecida.')
        ids.update(str(x[k]) for k in ('uuid','partuuid') if x.get(k))
    for folder in ('by-path','by-uuid','by-partuuid','by-label','by-partlabel'):
        for p in Path('/dev/disk',folder).glob('*'):
            if os.path.realpath(p) in names:
                ids.add(str(p))
    identifiers=[x for x in (d.get('serial'),d.get('wwn')) if known(x)]
    for x in desc(d):
        if x.get('label'):
            ids.add('LABEL='+x['label'])
    configs = [Path('/proc/swaps'),Path('/etc/pve/storage.cfg')]
    if Path('/etc/fstab').exists(): configs.append(Path('/etc/fstab'))
    configs += [p for p in map(Path,('/etc/crypttab','/etc/pve/ceph.conf','/etc/mdadm/mdadm.conf','/etc/multipath.conf','/etc/lvm/devices/system.devices')) if p.exists()]
    if not esp and Path('/etc/kernel/proxmox-boot-uuids').exists():
        configs.append(Path('/etc/kernel/proxmox-boot-uuids'))
    for folder in ('/etc/systemd/system','/run/systemd/system','/run/systemd/generator'):
        base=Path(folder)
        if base.exists():
            configs.extend(u for u in base.rglob('*') if u.suffix in ('.mount','.swap','.automount','.service','.conf')
                           and u.is_file() and not u.is_symlink())
    for folder in ('qemu-server','lxc'):
        directory=Path('/etc/pve/local',folder)
        check(directory.is_dir(), 'pmxcfs indisponível.')
        configs.extend(directory.glob('*.conf'))
    for p in configs:
        data=p.read_text()
        check(not any(n.casefold() in data.casefold() for n in ids) and
              not any(re.search(r'(?<![A-Za-z0-9])'+re.escape(n)+r'(?![A-Za-z0-9])',data,re.I)
                      for n in identifiers), 'Referência em '+str(p))
        for ref in re.findall(r'/dev/[^,\s;"\']+', data):
            check(os.path.realpath(ref) not in names, 'Referência indireta em '+str(p))
    status=run('zpool','status','-LP')
    check('config:' in status, 'Não foi possível verificar as pools.')
    for line in status.splitlines():
        bits=line.split()
        if bits and bits[0].startswith('/dev/'):
            check(os.path.realpath(bits[0]) not in names, 'Membro de uma pool.')
    # Refuse raw handles (including QEMU) and check exclusive block access.
    devnums={x.get('maj:min') for x in desc(d)}
    for proc in Path('/proc').iterdir():
        if not proc.name.isdigit():
            continue
        try:
            for fd in (proc/'fd').iterdir():
                try:
                    # Ignore only this worker's exact reserved descriptors.
                    if proc.name==str(os.getpid()) and fd.name.isdecimal() and int(fd.name) in HELD:
                        continue
                    target=os.readlink(fd)
                    check(target not in names, 'Disco aberto por PID '+proc.name)
                    opened=fd.stat()
                    if stat.S_ISBLK(opened.st_mode):
                        check(f'{os.major(opened.st_rdev)}:{os.minor(opened.st_rdev)}' not in devnums,
                                  'Disco aberto por PID '+proc.name)
                except FileNotFoundError:
                    pass
        except (FileNotFoundError,ProcessLookupError):
            pass
    with exclusive('/dev/'+d['kname']):
        pass


@contextlib.contextmanager
def exclusive(name):
    fd=os.open(name,os.O_RDONLY | os.O_EXCL | os.O_CLOEXEC)
    try:
        check(stat.S_ISBLK(os.fstat(fd).st_mode), 'Não é dispositivo de blocos.')
        yield
    finally:
        os.close(fd)


def firmware():
    root=Path('/sys/firmware/efi')
    if not root.is_dir():
        return 'BIOS',None
    var=root/'efivars'/'SecureBoot-8be4df61-93ca-11d2-aa0d-00e098032b8c'
    check(var.is_file(),'UEFI SecureBoot indisponível.')
    flag=var.read_bytes()
    check(len(flag)==5 and flag[4] in (0,1),'UEFI SecureBoot inválido.')
    return 'UEFI',bool(flag[4])


ESP_REGISTRY=Path('/etc/kernel/proxmox-boot-uuids')
BOOT_DIR=Path('/boot')
UUID_DIR=Path('/dev/disk/by-uuid')


def esp_registry(entries):
    registered={}
    disks=ls()
    for line in ESP_REGISTRY.read_text(encoding='ascii').splitlines():
        ident=line.strip().upper()
        if not ident or ident.startswith('#'):
            continue
        valid(r'[A-F0-9]{4}-[A-F0-9]{4}',ident)
        check(ident not in registered and len(registered)<64,'Registo de ESP duplicado ou inválido.')
        matches=[(disk,d) for disk in disks for d in desc(disk) if (d.get('uuid') or '').upper()==ident]
        check(len(matches)==int(ident in entries),'ESP ambígua ou estado de arranque divergente.')
        link='/dev/disk/by-uuid/'+ident
        if not matches:
            check(not os.path.lexists(link),'Referência ESP ambígua.')
            registered[ident]=None
            continue
        disk,d=matches[0]
        check(disk['type']=='disk' and d['type']=='part' and d.get('fstype')=='vfat'
              and str(d.get('parttype')).lower().startswith('c12a7328') and d.get('partuuid')
              and os.path.realpath(link)=='/dev/'+d['kname'],'ESP registada divergente.')
        checkid(disk,disks)
        check(sum(str(p.get('partuuid')).lower()==d['partuuid'].lower() for drive in disks
                  for p in desc(drive))==1,'PARTUUID da ESP duplicado.')
        registered[ident]=esp_identity(disk,d['partuuid'])
    check(entries.keys()<=registered.keys(),'Registo de ESP incompleto.')
    return registered


def esp_identity(disk,partuuid):
    return dict(partuuid=partuuid,serial=disk.get('serial'),wwn=disk.get('wwn'))


def esp_notice(cfg):
    if not cfg:
        return ''
    lines=[tr('boot')]
    for uuid,disk in sorted(cfg['registered'].items()):
        desc=(disk['serial'] or disk['wwn'] or disk['partuuid']) if disk else tr('unknown')
        lines.append('ESP '+uuid+' · '+desc)
    return '\n'.join(lines)


def detect_boot(uuid,extra=None):
    report=run('proxmox-boot-tool','status')
    mode,secure=firmware()
    headers=re.findall(r'(?im)^\s*System currently booted with (legacy bios|uefi)\s*$',report)
    expected='uefi' if mode=='UEFI' else 'legacy bios'
    check(len(headers)==1 and headers[0].lower()==expected,'Firmware e modo de arranque divergentes.')
    entries={}
    versions={}
    for line in report.splitlines():
        if 'is configured with:' not in line.lower():
            continue
        match=re.fullmatch(r'([A-F0-9]{4}-[A-F0-9]{4}) is configured with:\s*(grub|uefi)\s*\(versions:\s*([^()]+)\)',line.strip(),re.I)
        check(match and match[3].strip(),'Configuração de arranque ambígua ou sem kernel.')
        ident=match[1].upper()
        check(ident not in entries,'ESP duplicada.')
        entries[ident]=match[2].lower()
        kernels=re.split(r'(?:\s*,\s*|\s+)',match[3].strip())
        check(len(kernels)==len(set(kernels))<=32 and all(re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9.+_-]{0,95}',v)
              for v in kernels),'Versões de kernel ambíguas.')
        versions[ident]=sorted(kernels)
    check(uuid and uuid.upper() in entries and len(set(entries.values()))==1,
          'ESP não registada ou com configurações mistas.')
    if extra:
        check(extra.upper()!=uuid.upper() and extra.upper() in entries,'UUID novo não registado.')
    loader='GRUB' if entries[uuid.upper()]=='grub' else 'systemd-boot'
    check(loader=='GRUB' or (mode=='UEFI' and secure is False),'Arranque incompatível com Secure Boot ou BIOS.')
    return dict(mode=mode,loader=loader,secure=secure,uuid=uuid,entries=entries,
                versions=versions,registered=esp_registry(entries))


def boot_label(cfg):
    if not cfg:
        return 'ZFS'
    return cfg['mode']+' · '+cfg['loader']+(' · Secure Boot '+('ON' if cfg['secure'] else 'OFF') if cfg['mode']=='UEFI' else '')


def sigs(d):
    results=[]
    for name in sorted(paths(d)):
        lines=run('wipefs','--no-act','--noheadings','--output','TYPE,OFFSET',name)
        for s in lines.splitlines():
            check(s.split()[0].lower() in ('gpt','pmbr','ufs'), 'Assinatura protegida em '+name+' '+s)
        results.append([name,lines])
    return results


def layout(d):
    return [[x['start'],x['size'],x['parttype']] for x in
            sorted(d.get('children',[]),key=lambda x:x['start'])]


def source_profile(t, sources):
    root=run('findmnt','-n','-o','SOURCE','/')
    check('/ROOT/' in root, 'Este perfil exige raiz Proxmox em ZFS.')
    if root.split('/')[0] == t['pool']:
        check(len(t['groups'])==1 and t['groups'][0]['name'].startswith('mirror-')
              and len(sources)==1 and (t['old']['path'].endswith('-part3') or t['old']['path']==t['old']['guid'])
              and t['peers'][0]['path'].endswith('-part3'), 'Arranque requer mirror de dois membros part3.')
        src=sources[0]
        parts=sorted(src.get('children',[]),key=lambda x:x['start'])
        check(src['pttype']=='gpt' and len(parts)==3 and
              [str(x['parttype']).lower()[:8] for x in parts]==['21686148','c12a7328','6a898cc3']
              and parts[1]['fstype']=='vfat' and parts[2]['fstype']=='zfs_member'
              and os.path.realpath(t['peers'][0]['path'])=='/dev/'+parts[2]['kname'],
              'GPT de arranque não reconhecida.')
        return 'boot',detect_boot(parts[1]['uuid']),root
    for member,disk in zip(t['peers'],sources):
        if not re.search(r'-part\d+$',member['path']):
            continue
        parts=sorted(disk.get('children',[]),key=lambda p:p['start'])
        check(member['path'].endswith('-part1') and disk['pttype']=='gpt' and len(parts) in (1,2)
              and str(parts[0]['parttype']).lower().startswith('6a898cc3') and parts[0]['fstype']=='zfs_member'
              and os.path.realpath(member['path'])=='/dev/'+parts[0]['kname'] and
              (len(parts)==1 or (parts[1]['kname'].endswith('9') and
              str(parts[1]['parttype']).lower().startswith('6a945a3b') and not parts[1].get('fstype'))),
              'Layout ZFS de dados não reconhecido.')
    check(not re.search(r'-part\d+$',t['old']['path']) or t['old']['path'].endswith('-part1'),
          'Partição de dados não suportada.')
    return 'data','',''


def inspect(pool, leaf, dest, after=None):
    check(stable(dest),'Destino sem referência persistente.')
    t=topology(pool)
    check(leaf==t['old']['path'], 'Membro antigo divergente.')
    disks,links=ls(),aliases()
    def physical(path):
        matches=[x for x in disks if x['type']=='disk' and links.get(path) in paths(x)]
        check(len(matches)==1,'Disco ausente ou ambíguo '+path)
        checkid(matches[0],disks)
        return matches[0]
    d=physical(dest)
    origin=old_identity(t,disks,links)
    target_kind,target_ref=identifier(d,dest)
    check(origin['serial'].casefold()!=target_ref.casefold(),'Série de origem igual ao destino.')
    check(links[dest]=='/dev/'+d['kname'], 'O destino deve ser um disco inteiro.')
    for group in t['groups']:
        for member in group['leaves']:
            check(member['path']!=dest and not member['path'].startswith(dest+'-part')
                  and links.get(member['path']) not in paths(d), 'Destino já pertence à pool.')
            if member['state']=='ONLINE':
                physical(member['path'])
    peers=[physical(x['path']) for x in t['peers']]
    distinct_roles(origin,d,[physical(m['path']) for g in t['groups'] for m in g['leaves'] if m['state']=='ONLINE'])
    profile,report,root=source_profile(t,peers)
    for p in peers:
        check(d['size']>=p['size'] and d['log-sec']==p['log-sec'] and d['phy-sec']==p['phy-sec'],
              'Destino pequeno ou setores incompatíveis.')
    if profile=='data':
        check(not d.get('children') and not d.get('pttype') and not d.get('fstype'),
              'Para dados só são aceites discos sem partições e sem assinaturas.')
    usage(d,links)
    signatures=sigs(d)
    if profile=='data':
        check(not any(line for _,line in signatures),'Disco de dados com assinatura.')
    if after:
        check(d.get('ptuuid') and all(x.get('ptuuid')!=d['ptuuid'] for x in disks if x is not d and x['type']=='disk'),
              'GUID GPT duplicado ou ausente.')
        check(profile=='boot' and layout(d)==layout(peers[0]) and d['pttype']=='gpt',
              'GPT final divergente.')
        used={x['partuuid'] for x in peers[0]['children']}
        new={x['partuuid'] for x in d['children']}
        other={x.get('partuuid') for disk in disks if disk is not d for x in desc(disk)}
        check(len(new)==3 and all(new) and not (used | other) & new, 'GUIDs de partição inválidos.')
        for i,part in enumerate(sorted(d['children'],key=lambda x:x['start']),1):
            check(links.get(dest+'-part'+str(i))=='/dev/'+part['kname'], 'Ligação de partição incorreta.')
    fixed=dict(origin=origin,target_kind=target_kind,target_ref=target_ref,node=NODE,boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
               topology=t,source=[identity(x) for x in peers],source_gpt=layout(peers[0]),source_ptuuid=peers[0].get('ptuuid'),
               source_parts=[x.get('partuuid') for x in peers[0].get('children',[])],
               destination=dest,device=identity(d),profile=profile,boot=report)
    fixed['siblings']={m['path']:identity(physical(m['path'])) for g in t['groups'] for m in g['leaves']
                       if m['state']=='ONLINE' and m not in t['peers']}
    fixed['bindings']={path:binding(physical(path),path,links) for path in protected(fixed)}
    if report:
        fixed['root_dataset']=root
    if after:
        check(fixed==after['fixed'], 'Identidade ou pool mudou após GPT. Interrompido.')
    return dict(fixed=fixed,before=d,signatures=signatures)


def phrase(p):
    f=p['fixed']
    t=f['topology']
    return f"ZFS {t['pool']} {t['old']['guid']}"


def summary(p):
    f=p['fixed']
    t=f['topology']
    lines=[f"{tr('node')}  {f['node']}   |   ZFS {t['pool']}   |   GUID {t['guid']}",
           '',tr('source').upper()+'    '+label(f['origin']['kind'])+'  [ '+f['origin']['serial']+' ]   ('+f['origin']['via']+')',
           t['old']['state']+'   '+t['old']['path'], 'GUID '+t['old']['guid'],
           '',tr('target').upper()+'    '+label(f['target_kind'])+'  [ '+f['target_ref']+' ]',
           display(f['device'],f['target_ref']),f['destination'],
           f"WWN {f['device']['wwn']}   |   diskseq {f['device']['diskseq']}",
           '',tr('keep').upper()+'   '+', '.join(protected_ids(f)),
           '',tr('parts')+' · '+tr('target')]
    for x in p['before'].get('children',[]):
        lines.append(f"  {x['kname']}   {x['size']/2**20:.2f} MiB   {x['fstype'] or x['parttype'] or tr('unknown')}")
    if not p['before'].get('children'):
        lines.append('  0')
    if f['origin'].get('occupant'):
        lines+=['',tr('occupant'),display(f['origin']['occupant'])]
    lines.extend(protected_view(f))
    if not has_content(p):
        lines+=['',tr('unrecognized')]
    lines+=['',tr('erase')]
    if f['profile']=='boot':
        lines += ['GPT → GUID → ZFS part3 → ONLINE → '+boot_label(f['boot']),esp_notice(f['boot'])]
    else:
        lines += ['ZFS → '+f['destination']]
    return '\n'.join(lines)


def save(path,data):
    with path.open('x') as out:
        json.dump(data,out,sort_keys=True)


def plan(pool,leaf,dest,tag,choice,web=False):
    inv=inventory(pool,leaf)
    check(inv['tag']==tag and any(x['tag']==choice and x['path']==dest for x in inv['choices']),
          'Seleção desatualizada. Reabrir detalhes.')
    p=inspect(pool,leaf,dest)
    check(key([p['fixed']['topology'],p['fixed']['origin']])==tag and key(p['before'] | p['fixed']['device'])==choice,
          'Disco ou topologia alterados.')
    p['sourceInfo']=inv['details']
    p['targetInfo']=next(x['details'] for x in inv['choices'] if x['path']==dest and x['tag']==choice)
    p['lang']=LANG
    p['channel']='web' if web else 'cli'
    token=secrets.token_hex(16)
    save(BASE/token,dict(created=time.monotonic(),snapshot=p))
    return dict(token=token,summary=summary(p),blocked=write_policy(p),phrase=phrase(p),lang=LANG,node=NODE,pool=pool,boot=boot_label(p['fixed']['boot']),
                old=leaf,dest=dest,source=p['fixed']['origin']['serial'],target=p['fixed']['target_ref'],
                wwn=p['fixed']['device']['wwn'],keep=protected_ids(p['fixed']),sourceKind=p['fixed']['origin']['kind'],targetKind=p['fixed']['target_kind'])


def load(token,armed=False):
    valid(r'[0-9a-f]{32}',token)
    file=BASE/token
    check(file.is_file() and not file.is_symlink(),'Plano inexistente ou já utilizado.')
    data=json.loads(file.read_text())
    language(data['snapshot']['lang'])
    check(0<=time.monotonic()-data['created']<TTL,'Plano expirado. Criar outro.')
    if armed:
        auth=BASE/(token+'.ok')
        check(auth.is_file() and not auth.is_symlink() and auth.read_text()==key(data),'Autorização local ausente ou divergente.')
    return data['snapshot']


def arm(token):
    check(sys.stdin.isatty(),'É necessário terminal local interativo.')
    p=load(token)
    require_fresh(p)
    check(p['channel']=='cli','Canal de autorização inválido.')
    check(not (BASE/(token+'.ok')).exists(),'Plano já utilizado.')
    print(summary(p))
    print(tr('ack')+'   VM / CT')
    source=input(tr('source')+' · '+label(p['fixed']['origin']['kind'])+' [ '+p['fixed']['origin']['serial']+' ] > ')
    check(source==p['fixed']['origin']['serial'],'Confirmação da origem inválida.')
    target=input(tr('target')+' · '+label(p['fixed']['target_kind'])+' [ '+p['fixed']['target_ref']+' ] > ')
    confirm_serials(p,source,target)
    with lock():
        check(load(token)==p, 'Plano alterado.')
        data=json.loads((BASE/token).read_text())
        check(data['snapshot']==p,'Plano alterado.')
        with (BASE/(token+'.ok')).open('x') as f:
            f.write(key(data))
    audit(['arm',source,target,p['fixed']['destination']])
    print('OK · 1× · TTL 10 min')


def confirm_serials(p,source,target):
    f=p['fixed']
    distinct_roles(f['origin'],f['device'],f['source'])
    check(source not in protected_ids(f) and target not in protected_ids(f),'Conflito com membro saudável.')
    check(source==f['origin']['serial'] and target==f['target_ref'] and source!=target,
          'Confirmação das séries inválida.')


def guard(f):
    link=f['destination']
    d=f['device']
    check(os.path.realpath(link)=='/dev/'+d['kname'] and
          Path('/sys/class/block',d['kname'],'diskseq').read_text().strip()==d['diskseq'],
          'Destino reconectado ou renomeado.')
    s=os.stat(link)
    check(stat.S_ISBLK(s.st_mode) and f'{os.major(s.st_rdev)}:{os.minor(s.st_rdev)}'==d['maj:min'],
          'Dispositivo de destino alterado.')


def audit_step(token,step):
    print(step,flush=True)
    audit([token,step])


def lab_required():
    check(ledger.lab_enabled(BASE),'Modo só de leitura. Escrita de laboratório desativada.')


def has_content(p):
    d=p['before']
    return bool(d.get('children') or d.get('pttype') or d.get('ptuuid') or d.get('fstype') or
                d.get('uuid') or d.get('label') or any(sig.strip() for _,sig in p['signatures']))


def write_policy(p):
    if not ledger.lab_enabled(BASE):
        return tr('readonly')
    if has_content(p):
        return tr('protected')
    f=p['fixed']
    if any(link.startswith(PORT) or not any(known(d.get(k)) for k in ('serial','wwn'))
           for link,d in [(f['destination'],f['device']),*protected(f).items()]):
        return tr('serial')+' · WWN'
    if any(rec['phase']=='BOOT_VERIFIED' and rec['snapshot']['fixed']['topology']['guid']==f['topology']['guid']
           for rec in ledger.records()):
        return tr('busy')
    if list(BASE.glob('*.boot')) or ledger.active():
        return tr('busy')
    return ''


def require_fresh(p):
    lab_required()
    reason=write_policy(p)
    check(not reason,'Disco protegido ou outra operação em curso. '+reason)


@contextlib.contextmanager
def reservation(f, path, part=None):
    """Cooperative lock plus kernel availability probe, never a universal exclusion.
    Pin the whole disk and the specific partition while the utility owns the write.
    Release before waiting for udev. Hardware handoff is lab-only.
    """
    guard(f)
    targets=[(f['destination'],f['device'])]
    if part is not None:
        targets.append((path,part))
    with contextlib.ExitStack() as stack:
        for location,dev in targets:
            fd=os.open(location,os.O_RDONLY | os.O_CLOEXEC | os.O_NONBLOCK)
            stack.callback(os.close,fd)
            fcntl.flock(fd,fcntl.LOCK_EX | fcntl.LOCK_NB)
            st=os.fstat(fd)
            check(stat.S_ISBLK(st.st_mode) and
                  f'{os.major(st.st_rdev)}:{os.minor(st.st_rdev)}'==dev['maj:min'] and
                  os.stat(location).st_rdev==st.st_rdev and
                  os.path.realpath(location)=='/dev/'+dev['kname'],'Destino divergente.')
            HELD.add(fd)
            stack.callback(HELD.discard,fd)
        with exclusive(path):
            guard(f)
        yield


def check_tasks():
    tasks=json.loads(run('pvesh','get','/nodes/'+NODE+'/tasks','--source','active','--limit','500','--output-format','json'))
    check(isinstance(tasks,list) and len(tasks)<500 and all(
        isinstance(task,dict) and task.get('upid') and task.get('type') and
        (task['upid']==WORKER or task['type'] in ('vncshell','vncproxy','termproxy','spiceproxy'))
        for task in tasks),'Tarefas concorrentes ou inventário indisponível.')


def healthy_bindings(f):
    # Recheck the entire protected set after the final ZFS observation.
    links=aliases()
    disks=ls()
    expected=dict(f.get('siblings',{}))
    expected.update({p['path']:d for p,d in zip(f['topology']['peers'],f['source'])})
    distinct_roles(f['origin'],f['device'],list(expected.values()))
    for path,saved in expected.items():
        matches=[d for d in disks if links.get(path) in paths(d)]
        check(len(matches)==1 and identity(matches[0])==saved,'Membro saudável alterado antes da escrita.')
        checkid(matches[0],disks)
        check_binding(f,matches[0],path,links)


def write_step(r,phase,path,args,validate,part=None,**facts):
    lab_required()
    f=current_fixed(r)
    check_tasks()
    previous=r['phase']
    # Logging an intent may involve disk I/O. Repeat the checks AFTER fsync.
    ledger.advance(r,phase,worker=WORKER,**facts)
    submitted=False
    try:
        audit_step(r['id'],phase+' · '+path)
        check_tasks()
        validate()
        with reservation(f,path,part), contextlib.ExitStack() as peers:
            if phase=='BOOT_INITIALIZING':
                for entry in facts['esp_scope']:
                    fd=writer_guard.pin(entry)
                    peers.callback(os.close,fd)
                    fcntl.flock(fd,fcntl.LOCK_EX | fcntl.LOCK_NB)
                    HELD.add(fd)
                    peers.callback(HELD.discard,fd)
            check_tasks()
            # Repeat the complete phase-specific validation under the disk locks.
            # Do not keep O_EXCL across an external tool's independent open.
            validate()
            if part is not None:
                current=next((x for x in ls() if x['kname']==f['device']['kname']),None)
                check(current and identity(current)==f['device'] and part in current.get('children',[])
                      and os.path.realpath(path)=='/dev/'+part['kname'],'Partição trocada antes da escrita.')
            pool=f['topology']['pool']
            if phase in ('GPT_WRITING','REPLACE_SUBMITTING'):
                check(topology(pool)==f['topology'],'Topologia alterada durante a reserva.')
            else:
                online(f,r['facts']['new_guid'])
            healthy_bindings(f)
            lab_required()
            guard(f)
            if part is not None:
                check(os.path.realpath(path)=='/dev/'+part['kname'],'Partição trocada na submissão.')
            submitted=True
            try:
                return run(*args,write=True,watch=(r['id'],len(r['events']),r))
            except NotLaunched:
                submitted=False
                raise
    except Exception as exc:
        if not submitted:
            # There is no ambiguity before invoking the writer. New confirmations
            # are mandatory and consumed proofs cannot survive this transition.
            ledger.advance(r,'CANCELLED' if previous=='PREPARED' else previous,
                           refused_before_submission=phase,
                           refusal_reason='NOT_STARTED' if isinstance(exc,NotLaunched) else 'VALIDATION')
        raise


def template_guard(src, dest, f):
    # lsblk START uses 512-byte units. sgdisk reports logical sectors.
    sector=f['source'][0]['log-sec']
    for number,(start,size,kind) in enumerate(f['source_gpt'],1):
        info=run('sgdisk','--info='+str(number),src)
        match=re.search(r'(?im)^Partition unique GUID: ([0-9a-f-]+)$',info)
        check(match and match[1].casefold()==f['source_parts'][number-1].casefold()
              and re.search(r'(?im)^Partition GUID code: '+re.escape(kind)+r'\b',info)
              and re.search(r'(?m)^Attribute flags: 0{16}$',info)
              and re.search(r'(?m)^First sector: '+str(start*512//sector)+r'\b',info)
              and re.search(r'(?m)^Last sector: '+str((start*512+size)//sector-1)+r'\b',info),
              'Atributos GPT ou geometria de origem divergentes.')
        # Probe each future partition before placing any table on the media.
        probe=subprocess.run(['blkid','-p','-O',str(start*512),'-S',str(size),'-o','export',dest],
                             env=ENV,capture_output=True,timeout=25,stdin=subprocess.DEVNULL)
        check(probe.returncode==2 and not probe.stdout and not probe.stderr,
              'Assinatura ou leitura incerta no destino.')


def verify_gpt(dest):
    report=run('sgdisk','--verify',dest)
    # Alignment notes can precede the summary on otherwise valid GPT layouts.
    check(re.search(r'^No problems found[.]',report,re.M) and not re.search(
        r'(?im)^(warning|error|problem|invalid|corrupt|found [1-9])|CRC mismatch',report),'GPT inválida.')
    return report


def check_gpt(p):
    f=p['fixed']
    t=f['topology']
    dest=f['destination']
    verify_gpt(dest)
    actual=inspect(t['pool'],t['old']['path'],dest,after=p)
    parts=sorted(actual['before']['children'],key=lambda x:x['start'])
    check(not actual['before'].get('fstype') and not any('ufs' in sig.lower() for _,sig in actual['signatures']),
          'Assinatura no disco.')
    check(all(not x.get('fstype') for x in parts),'Assinatura nas novas partições.')
    check(all(not sig for name,sig in actual['signatures'] if name!='/dev/'+f['device']['kname']),
          'Assinatura na nova partição.')
    return parts,actual['before']['ptuuid']


def submit_replace(r):
    p=r['snapshot']
    f=p['fixed']
    t=f['topology']
    dest=f['destination']
    part=None
    if f['profile']=='boot':
        dest+='-part3'
        part=check_gpt(p)[0][2]
    def validate():
        if part:
            parts,gpt=check_gpt(p)
            check(gpt==r['facts']['gpt'] and [x['partuuid'] for x in parts]==r['facts']['newparts'] and parts[2]==part,
                  'Partição trocada antes do replace.')
        else:
            current=inspect(t['pool'],t['old']['path'],dest)
            check(current['fixed']==f and not has_content(current),
                  'Disco de dados alterado.')
        check(topology(t['pool'])==t,'Última verificação da pool falhou.')
    write_step(r,'REPLACE_SUBMITTING',dest,('zpool','replace',t['pool'],t['old']['guid'],dest),validate,part)
    final=run('zpool','status','-P',t['pool'])
    check(any(line.split() and line.split()[0] in {dest,dest+'-part1'} for line in final.splitlines()),
          'Replace aceite, mas o novo caminho não aparece no estado. Inspecionar manualmente e não repetir.')
    # This is submission, not proof of completion. Review verifies the final tree.
    if re.search(r'resilver in progress|resilvering|replacing-',final,re.I):
        reconcile(r)
    audit_step(r['id'],'ZFS · '+tr('status')+' '+t['pool'])
    if f['profile']=='data' and r['phase']!='RESILVERING' and re.search(r'state:\s+ONLINE',final):
        reconcile(r)


def execute(p,token):
    require_fresh(p)
    f=p['fixed']
    t=f['topology']
    dest=f['destination']
    args=(t['pool'],t['old']['path'],dest)
    def validate():
        check(inspect(*args)=={k:p[k] for k in ('fixed','before','signatures')},
              'Alteração após simulação. Não foi iniciada a escrita.')
        check(topology(t['pool'])==t,'Topologia alterada.')
    check_tasks()
    validate()
    if f['profile']=='boot':
        with tempfile.TemporaryDirectory(dir=BASE) as folder:
            try:
                baseline=verify_registered(f)
            except (OSError,ValueError,subprocess.TimeoutExpired) as exc:
                raise Stop('ESP ou ferramenta de arranque indisponível. '+str(exc)) from exc
            backup=folder+'/origem.gpt'
            src=t['peers'][0]['path'].removesuffix('-part3')
            check(os.path.realpath(src)=='/dev/'+f['source'][0]['kname'],'Origem divergente.')
            verify_gpt(src)
            template_guard(src,dest,f)
            validate()
            run('sgdisk','--backup='+backup,src)
            verify_gpt(src)
            template_guard(src,dest,f)
            validate()
            r=ledger.start(p,WORKER)
            relocate=('--move-second-header',) if f['device']['size']>f['source'][0]['size'] else ()
            write_step(r,'GPT_WRITING',dest,('sgdisk','--load-backup='+backup,*relocate,'--randomize-guids',dest),validate,baseline=baseline)
        guard(f)
        run('blockdev','--rereadpt',dest)
        run('udevadm','settle','--timeout=15')
        parts,gpt=check_gpt(p)
        ledger.advance(r,'GPT_VERIFIED',gpt=gpt,newparts=[x['partuuid'] for x in parts])
    else:
        r=ledger.start(p,WORKER)
    submit_replace(r)
    if f['profile']=='boot':
        print('ZFS → '+boot_label(f['boot'])+' → '+(tr('status') if p.get('channel')=='web'
              else 'disk-replace-wizard boot '+r['id']))


@contextlib.contextmanager
def lock():
    with (BASE/'lock').open('a') as f:
        try:
            fcntl.flock(f,fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Stop('Outra operação está em curso.')
        HELD.add(f.fileno())
        try:
            yield
        finally:
            HELD.discard(f.fileno())


WEB_TTL=120


def challenge(op,token,p,lang):
    proof=secrets.token_hex(24)
    save(BASE/(proof+'.web'),dict(created=time.monotonic(),digest=key([op,token,p,lang])))
    return proof


def consume(proof,op,token,p,lang):
    valid(r'[0-9a-f]{48}',proof)
    file=BASE/(proof+'.web')
    check(file.is_file() and not file.is_symlink(),'Autorização inexistente ou já utilizada.')
    item=json.loads(file.read_text())
    file.unlink()
    check(0<=time.monotonic()-item['created']<WEB_TTL,'Plano expirado.')
    check(item['digest']==key([op,token,p,lang]),'Autorização divergente.')


def verify(p,source,target,confirm,ack):
    confirm_serials(p,source,target)
    check(ack=='1','Confirmação de backups inválida.')
    check(confirm==phrase(p),'Frase de confirmação incorreta.')


def authorize(token,source,target,confirm,ack,pool,lang):
    with lock():
        p=load(token)
        f=p['fixed']
        t=f['topology']
        check(p['channel']=='web' and p['lang']==lang and t['pool']==pool and f['node']==NODE,'Plano divergente.')
        require_fresh(p)
        verify(p,source,target,confirm,ack)
        check(inspect(pool,t['old']['path'],f['destination'])=={k:p[k] for k in ('fixed','before','signatures')},
              'Inventário alterado.')
        check(load(token)==p,'Plano alterado.')
        proof=challenge('apply',token,p,lang)
        audit(['authorize-web',NODE,pool,source,target])
        return dict(node=NODE,pool=pool,old=t['old']['path'],lang=lang,proof=proof,token=token,
                    source=source,target=target,boot=boot_label(f['boot']),dest=f['destination'],
                    phrase=phrase(p),wwn=f['device']['wwn'],keep=protected_ids(f))


def apply(token,confirm,source,target,ack,web_lang=None,proof=None,pool=None):
    with lock():
        web=web_lang is not None
        p=load(token,not web)
        f=p['fixed']
        check(p['channel']==('web' if web else 'cli'),'Canal de autorização divergente.')
        if web:
            check(web_lang==p['lang'] and f['node']==NODE and f['topology']['pool']==pool,'Idioma ou nó alterado.')
            consume(proof,'apply',token,p,web_lang)
        require_fresh(p)
        verify(p,source,target,confirm,ack)
        if not web:
            (BASE/(token+'.ok')).unlink()
        (BASE/token).unlink()
        audit(['inicio',f['node'],f['topology']['pool']])
        execute(p,token)


def boot_check(f,accepted=None):
    t=f['topology']
    dest=f['destination']
    guard(f)
    check(f['node']==NODE and f['profile']=='boot' and
          Path('/proc/sys/kernel/random/boot_id').read_text().strip()==f['boot_id'],'Sessão de arranque diferente.')
    check(run('zpool','get','-Ho','value','guid',t['pool'])==t['guid'],'Outra pool.')
    a=rows(run('zpool','status','-P',t['pool']))
    check(len(a)==4 and all(x[2]=='ONLINE' for x in a) and a[0][1]==t['pool']
          and {a[2][1],a[3][1]}=={t['peers'][0]['path'],dest+'-part3'}, 'Mirror não está ONLINE ou membros diferentes.')
    disks=ls()
    peer=f['source'][0]
    src=next((x for x in disks if x['kname']==peer['kname']),None)
    check(src is not None and identity(src)==peer and layout(src)==f['source_gpt'] and src.get('ptuuid')==f['source_ptuuid'],'Origem saudável alterada.')
    checkid(src,disks)
    original=sorted(src['children'],key=lambda x:x['start'])
    check(original[1]['uuid']==f['boot']['uuid'] and original[1]['fstype']=='vfat' and
          os.path.realpath(t['peers'][0]['path'])=='/dev/'+original[2]['kname'] and
          [x.get('partuuid') for x in src['children']]==f['source_parts'],'ESP de origem divergente.')
    check(run('findmnt','-n','-o','SOURCE','/')==f.get('root_dataset'),'Raiz ZFS divergente.')
    check(detect_boot(f['boot']['uuid'])==(accepted or f['boot']),'Modo de arranque alterado.')
    d=next((x for x in disks if x['kname']==f['device']['kname']),None)
    check(d is not None,'Destino ausente.')
    checkid(d,disks)
    check(identity(d)==f['device'] and layout(d)==f['source_gpt'],'Geometria ou identidade diferente.')
    parts=sorted(d['children'],key=lambda x:x['start'])
    check(d.get('ptuuid')==f['gpt'] and [x['partuuid'] for x in parts]==f['newparts'],'Partições alteradas desde o replace.')
    esp=dest+'-part2'
    check(os.path.realpath(esp)=='/dev/'+parts[1]['kname'] and
          os.path.realpath(dest+'-part3')=='/dev/'+parts[2]['kname'] and
          not any(parts[1]['mountpoints'] or []) and not parts[1].get('children') and
          parts[1]['partuuid'] not in f['source_parts'], 'ESP não corresponde ao destino.')
    usage(parts[1],aliases(),esp=True)
    return esp,parts[1]


def current_fixed(r):
    """Rediscover only strong identities across a reboot. Never trust a reused path."""
    f=json.loads(json.dumps(r['snapshot']['fixed']))
    distinct_roles(f['origin'],f['device'],f['source'])
    check(f['origin']['serial'] not in protected_ids(f) and f['target_ref'] not in protected_ids(f),
          'Conflito com membro saudável.')
    if 'versions' in r['facts']:
        f['boot']['versions']=r['facts']['versions']
    if 'newparts' in r['facts']:
        f['newparts']=r['facts']['newparts']
        f['gpt']=r['facts']['gpt']
    boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip()
    check(f['node']==NODE,'Nó divergente.')
    if boot_id!=f['boot_id']:
        disks,links=ls(),aliases()
        def bind(saved,link):
            check(not link.startswith(PORT) and any(known(saved[k]) for k in ('serial','wwn')),
                  'Identidade física insuficiente após novo arranque.')
            candidates=[d for d in disks if d['type']=='disk' and links.get(link) in paths(d)]
            check(len(candidates)==1,'Referência divergente após novo arranque.')
            current=candidates[0]
            checkid(current,disks)
            updated=identity(current)
            check(all(saved[k]==updated[k] for k in saved if k not in ('kname','maj:min','diskseq')),
                  'Disco diferente após novo arranque.')
            return updated
        f['device']=bind(f['device'],f['destination'])
        f['source']=[bind(x,m['path']) for x,m in zip(f['source'],f['topology']['peers'])]
        f['siblings']={path:bind(saved,path) for path,saved in f['siblings'].items()}
        f['boot_id']=boot_id
    return f


def online(f,expected_guid=None,transient=False):
    """Validate both the physical path tree and the GUID tree, including sibling groups."""
    t=f['topology']
    pool=t['pool']
    guard(f)
    check(run('zpool','get','-Ho','value','guid',pool)==t['guid'],'Outra pool.')
    def tree(flag):
        return rows(run('zpool','status',flag,pool),transient)
    a,b=tree('-P'),tree('-g')
    check(a==tree('-P') and b==tree('-g'),'Topologia alterada durante verificação.')
    check(len(a)==len(b) and a[0][1]==pool and all((x[0],x[2])==(y[0],y[2]) for x,y in zip(a,b)),
          'Estado ZFS divergente.')
    check(len(set(x[1] for x in b[1:]))==len(b)-1,'GUIDs repetidos.')
    if transient:
        # A replacing vdev nests the old and new leaf under the selected slot.
        # Collapse only that exact pair for the same checks as a final tree.
        slots=[i for i,x in enumerate(a) if re.fullmatch(r'replacing-[0-9]+',x[1])]
        if slots:
            k=slots[0]
            check(len(slots)==1 and k+2<len(a) and a[k][0]==a[0][0]+4 and
                  a[k+1][0]==a[k+2][0]==a[k][0]+2 and a[k+1][1] in (t['old']['path'],t['old']['guid'])
                  and b[k+1][1]==t['old']['guid'] and a[k+1][2] in FAILED and
                  a[k][2] in ('ONLINE','DEGRADED'),'Grupo de reconstrução divergente.')
            for view in (a,b):
                view[k:k+3]=[(view[k][0],*view[k+2][1:])]
    check(all(state=='ONLINE' or (transient and depth<=a[0][0]+2 and state=='DEGRADED')
              for depth,_,state in a),'Pool ainda não está ONLINE.')
    check(len(a)==1+sum(1+len(g['leaves']) for g in t['groups']),'Topologia final divergente.')
    links=aliases()
    disks=ls()
    target=next((x for x in disks if x['kname']==f['device']['kname']),None)
    check(target is not None and identity(target)==f['device'] and
          links.get(f['destination'])=='/dev/'+target['kname'],'Destino divergente.')
    checkid(target,disks)
    same_origin(f,disks,links)
    distinct_roles(f['origin'],target,f['source'])
    i=1
    found=None
    for group in t['groups']:
        check(a[i][1]==group['name'] and b[i][1]==group['guid'] and
              a[i][0]==a[0][0]+2 and b[i][0]==b[0][0]+2,'Grupo ZFS alterado.')
        i+=1
        for leaf in group['leaves']:
            check(a[i][0]==a[0][0]+4 and b[i][0]==b[0][0]+4,'Hierarquia alterada.')
            path,guid=a[i][1],b[i][1]
            if leaf['guid']==t['old']['guid']:
                allowed={f['destination']+'-part3'} if f['profile']=='boot' else {f['destination'],f['destination']+'-part1'}
                check(path in allowed and links.get(path) in paths(target),'Membro de destino divergente.')
                found=valid(r'[1-9][0-9]{0,19}',guid)
                check(found!=t['old']['guid'] and (not expected_guid or found==expected_guid),'GUID novo divergente.')
            else:
                check((path,guid)==(leaf['path'],leaf['guid']) and links.get(path) not in paths(target),
                      'Membro saudável alterado.')
            i+=1
    siblings={m['path'] for g in t['groups'] for m in g['leaves'] if m['state']=='ONLINE' and m not in t['peers']}
    check(set(f.get('siblings',{}))==siblings,'Inventário de membros incompleto.')
    for path,saved in f.get('siblings',{}).items():
        matches=[d for d in disks if links.get(path) in paths(d)]
        check(len(matches)==1 and identity(matches[0])==saved,'Membro de outro grupo alterado.')
        checkid(matches[0],disks)
    for saved,peer in zip(f['source'],t['peers']):
        match=[d for d in disks if links.get(peer['path']) in paths(d)]
        check(len(match)==1 and identity(match[0])==saved,'Disco saudável alterado.')
    for path,saved in protected(f).items():
        check_binding(f,next(d for d in disks if d['kname']==saved['kname']),path,links)
    check(found and run('zpool','get','-Ho','value','guid',pool)==t['guid'],'Outra pool.')
    return found


def initialized(f,uuid):
    expected=dict(f['boot']['entries'])
    expected[uuid.upper()]=expected[f['boot']['uuid'].upper()]
    cfg=f['boot']
    versions=dict(cfg['versions'])
    versions[uuid.upper()]=versions[cfg['uuid'].upper()]
    registered=dict(cfg['registered'])
    registered[uuid.upper()]=esp_identity(f['device'],f['newparts'][1])
    return dict(cfg,entries=expected,versions=versions,registered=registered)


def verified_esp(f,uuid,accepted=None):
    esp,part=boot_check(f,accepted)
    check(part.get('fstype')=='vfat' and not part['ro'] and not part['rm'] and part['uuid'] and
          part['uuid'].upper()==uuid.upper() and uuid.upper() not in f['boot']['registered'],
          'UUID da ESP divergente.')
    check(sum(1 for disk in ls() for dev in desc(disk) if
              (dev.get('uuid') or '').upper()==uuid.upper())==1,'ESP duplicada.')
    run('fsck.fat','-n',esp)
    return esp,part


def record_format(r,f):
    online(f,r['facts']['new_guid'])
    esp,part=boot_check(f)
    uuid=valid(r'[A-Fa-f0-9]{4}-[A-Fa-f0-9]{4}',part.get('uuid'))
    check(verified_esp(f,uuid)==(esp,part),'ESP alterada.')
    ledger.advance(r,'ESP_FORMATTED',esp_uuid=uuid.upper())


def fat_read(esp,name,limit,reference=None):
    """Stream without mounting. Only a read-only mtype observer may be stopped."""
    valid(r'/[a-zA-Z0-9._+/-]+',name)
    check('..' not in name.split('/'),'Caminho ESP inválido.')
    data=bytearray()
    count=0
    deadline=time.monotonic()+45
    with subprocess.Popen(['mtype','-i',esp,'::'+name],env=ENV,stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE,stderr=subprocess.DEVNULL) as reader:
        try:
            while True:
                left=deadline-time.monotonic()
                check(left>0 and select.select([reader.stdout],[],[],left)[0],'Leitura ESP expirou.')
                chunk=os.read(reader.stdout.fileno(),131072)
                if not chunk:
                    break
                count+=len(chunk)
                check(count<=limit,'Ficheiro ESP demasiado grande.')
                if reference is None:
                    data.extend(chunk)
                else:
                    check(reference.read(len(chunk))==chunk,'Conteúdo ESP divergente.')
            check(reader.wait(timeout=3)==0 and count>0,'Ficheiro ESP vazio ou ilegível.')
            if reference is not None:
                check(not reference.read(1) and count==limit,'Ficheiro ESP truncado.')
        finally:
            if reader.poll() is None:
                reader.kill()
    return bytes(data)


def verify_binary(esp,path):
    with (BOOT_DIR/Path(path).name).open('rb') as reference:
        st=os.fstat(reference.fileno())
        check(stat.S_ISREG(st.st_mode) and 0<st.st_size<=1024**3,'Kernel ou initrd inválido.')
        digest=hashlib.sha256()
        class Stream:
            def read(self,n=-1):
                data=reference.read(n)
                digest.update(data)
                return data
        fat_read(esp,path,st.st_size,Stream())
        after=os.fstat(reference.fileno())
        check((st.st_size,st.st_ctime_ns,st.st_mtime_ns)==(after.st_size,after.st_ctime_ns,after.st_mtime_ns)
              and os.path.samestat((BOOT_DIR/Path(path).name).stat(),after),'Ficheiro de arranque alterado.')


    return digest.hexdigest()


def verify_efi(esp,name,peer):
    data=fat_read(esp,name,32*1024**2)
    offset=int.from_bytes(data[60:64],'little')
    check(data.startswith(b'MZ') and offset>=64 and offset+96<=len(data)
          and data[offset:offset+6]==b'PE\x00\x00\x64\x86'
          and data[offset+24:offset+26]==b'\x0b\x02'
          and data[offset+92:offset+94]==b'\x0a\x00','Aplicação EFI x86-64 inválida.')
    def number(pos,width=4):
        return int.from_bytes(data[pos:pos+width],'little')
    count=number(offset+6,2)
    optional=number(offset+20,2)
    table=offset+24+optional
    headers=number(offset+84)
    entry=number(offset+40)
    check(1<=count<=96 and optional>=112 and number(offset+22,2)&2
          and table+count*40<=headers<=len(data),'Tabela PE/COFF inválida.')
    executable=False
    for pos in range(table,table+40*count,40):
        virtual,rva,size,start=(number(pos+i) for i in (8,12,16,20))
        if not size:
            continue
        check(headers<=start and start+size<=len(data),'Secção EFI truncada.')
        if number(pos+36)&0x20000000 and rva<=entry<rva+min(virtual,size):
            executable=True
    check(executable,'Entrada EFI inválida.')
    check(data==fat_read(peer,name,32*1024**2),'Aplicação EFI divergente da ESP saudável.')


    return data


def boot_pair(config,kernel,initrd,grub,root):
    # Limit support to explicit paths in a single entry. Never execute loader code.
    entries=[config]
    if grub:
        entries=re.findall(r'(?ms)^\s*menuentry\s+[^\n]*\{\s*$\n(.*?)^\s*\}\s*$',config)
    for entry in entries:
        lines=[line.split() for line in entry.splitlines() if line.strip()]
        linux=[l for l in lines if l[0] in ('linux','linuxefi')]
        init=[l for l in lines if l[0] in ('initrd','initrdefi')]
        opts=linux if grub else [l for l in lines if l[0]=='options']
        if (len(linux)==len(init)==len(opts)==1 and linux[0][1:2]==[kernel]
            and init[0][1:]==[initrd] and lines.index(linux[0])<lines.index(init[0])
            and [arg for arg in opts[0] if arg.startswith('root=')]==['root=ZFS='+root]):
            return True
    return False


def verify_files(esp,f,reference=False):
    """Check all configured versions and the selected entry. Hash files as read."""
    cfg=f['boot']
    grub=cfg['loader']=='GRUB'
    files=run('mdir','-i',esp,'-b','-s','::/').splitlines()
    manifest={}
    def required(name):
        check(sum(x.casefold()=='::'+name.casefold() for x in files)==1,'Ficheiro ESP ausente ou ambíguo.')
        return name
    def content(path,limit=2*1024**2):
        data=fat_read(esp,required(path),limit)
        manifest[path]=hashlib.sha256(data).hexdigest()
        return data
    root=run('findmnt','-n','-o','SOURCE','/')
    check(root==f['root_dataset'] and root.startswith(f['topology']['pool']+'/ROOT/'),'Raiz ZFS divergente.')
    if cfg['mode']=='UEFI':
        app='/EFI/proxmox/grubx64.efi' if grub else '/EFI/systemd/systemd-bootx64.efi'
        peer=str(UUID_DIR/valid(r'[A-F0-9]{4}-[A-F0-9]{4}',cfg['uuid'].upper()))
        check(reference or os.path.realpath(peer)!=os.path.realpath(esp),'ESP de referência duplicada.')
        for name,role in [(app,'grub' if grub else 'systemd')]+([('/EFI/proxmox/shimx64.efi','shim')] if cfg['secure'] else []):
            data=verify_efi(esp,required(name),peer)
            manifest[name]=hashlib.sha256(data).hexdigest()
            if cfg['secure']:
                manifest[role]=boot_safety.signed(run,check,role,data)
        fallback='/EFI/BOOT/BOOTX64.EFI'
        if any(x.casefold()=='::'+fallback.casefold() for x in files):
            data=content(fallback,32*1024**2)
            expected='/EFI/proxmox/shimx64.efi' if cfg['secure'] else app
            check(hashlib.sha256(data).hexdigest()==manifest[expected],'EFI fallback divergente.')
            if cfg['secure']:
                check(hashlib.sha256(content('/EFI/BOOT/grubx64.efi',32*1024**2)).hexdigest()==manifest[app],
                      'GRUB fallback divergente.')
    versions=cfg['versions'][cfg['uuid'].upper()]
    pairs=[]
    if grub:
        config=content('/grub/grub.cfg').decode('utf8')
    else:
        check(not any(x.lower().startswith('::/efi/linux/') for x in files),'UKI não suportado.')
        entries={x.rsplit('/',1)[1].casefold() for x in files
                 if x.lower().startswith('::/loader/entries/') and x.lower().endswith('.conf')}
        settings=content('/loader/loader.conf').decode('utf8')
        check(boot_safety.systemd_default(settings,entries,{'proxmox-'+v.lower()+'.conf' for v in versions}),
              'systemd-boot default divergente.')
    for version in versions:
        base='/EFI/proxmox/'+version+'/'
        if grub and boot_pair(config,'/vmlinuz-'+version,'/initrd.img-'+version,True,root):
            check(not boot_pair(config,base+'vmlinuz-'+version,base+'initrd.img-'+version,True,root),
                  'Caminhos GRUB ambíguos.')
            base='/'
        kernel=required(base+'vmlinuz-'+version)
        initrd=required(base+'initrd.img-'+version)
        pairs.append((kernel,initrd))
        if not grub:
            config=content('/loader/entries/proxmox-'+version+'.conf').decode('utf8')
        check(boot_pair(config,kernel,initrd,grub,root),'Configuração de arranque divergente.')
        for path in (kernel,initrd):
            manifest[path]=verify_binary(esp,path)
        if cfg['secure']:
            # Verify the exact bytes read from the ESP, never a later /boot lookup.
            image=fat_read(esp,kernel,256*1024**2)
            check(hashlib.sha256(image).hexdigest()==manifest[kernel],'Kernel alterado.')
            manifest['signer/'+version]=boot_safety.signed(run,check,'kernel',image)
    if grub:
        check(boot_safety.grub_default(config,lambda entry:any(boot_pair(entry,k,i,True,root) for k,i in pairs)),
              'GRUB default não verificável.')
    return manifest


def platform_evidence(f,cfg,paths,current=False):
    if cfg['mode']=='BIOS':
        result={}
        disks=ls()
        for uuid,esp in paths.items():
            matches=[(disk,part) for disk in disks for part in disk.get('children',[])
                     if '/dev/'+part['kname']==os.path.realpath(esp)]
            check(len(matches)==1,'ESP BIOS ambígua.')
            disk,part=matches[0]
            check(disk['type']=='disk' and disk['pttype']=='gpt' and
                  part['partuuid']==cfg['registered'][uuid]['partuuid'],'ESP BIOS divergente.')
            bios=[p for p in disk['children'] if str(p.get('parttype')).lower().startswith('21686148')]
            check(len(bios)==1 and bios[0]['size']>=4096,'EF02 ausente.')
            modules={}
            for module in ('normal','part_gpt','fat','linux'):
                data=fat_read(esp,'/grub/i386-pc/'+module+'.mod',4*1024**2)
                modules[module]=hashlib.sha256(data).hexdigest()
            result[uuid]=dict(modules=modules,code=boot_safety.bios('/dev/'+disk['kname'],'/dev/'+bios[0]['kname'],check,bios[0]['start']))
        return result
    report=run('efibootmgr','-v')
    check(not re.search(r'(?im)^BootNext:',report),'BootNext pendente. Rever UEFI.')
    path=('/EFI/proxmox/shimx64.efi' if cfg['secure'] else '/EFI/proxmox/grubx64.efi'
          if cfg['loader']=='GRUB' else '/EFI/systemd/systemd-bootx64.efi')
    if cfg['loader']=='systemd-boot':
        check(not any(str(p.get('parttype')).lower().startswith('bc13c2ff') for disk in ls()
                      for p in desc(disk)),'XBOOTLDR não suportado.')
        for name in ('LoaderEntryDefault','LoaderEntryOneShot','LoaderEntryPreferred'):
            variable=Path('/sys/firmware/efi/efivars')/(name+'-4a67b082-0a4c-41cf-b6c7-440b29bb8c4f')
            if variable.exists():
                entry=variable.read_bytes()[4:].decode('utf-16-le').rstrip('\0').casefold()
                check(all(entry in {'proxmox-'+v.lower()+'.conf' for v in vs}
                          for vs in cfg['versions'].values()),'Seleção EFI não verificada.')
    if cfg['secure']:
        mode=Path('/sys/firmware/efi/efivars/SetupMode-8be4df61-93ca-11d2-aa0d-00e098032b8c').read_bytes()
        check(len(mode)==5 and mode[4]==0,'UEFI SetupMode inválido.')
    result={}
    disks=ls()
    for uuid,esp in paths.items():
        matches=[(d,p) for d in disks for p in d.get('children',[]) if os.path.realpath(esp)=='/dev/'+p['kname']]
        check(len(matches)==1,'ESP ambígua.')
        disk,p=matches[0]
        geometry=(2,p['start']*512//disk['log-sec'],p['size']//disk['log-sec'])
        ids,_=boot_safety.nvram(report,cfg['registered'][uuid]['partuuid'],[path],check,
                                current and esp==f['destination']+'-part2',geometry)
        result[uuid]=ids
    return result


def verify_initramfs(version):
    names=run('lsinitramfs',str(BOOT_DIR/('initrd.img-'+version))).splitlines()
    check('init' in names and any(n.endswith('/zpool') for n in names)
          and any(n.endswith('/zfs') and 'scripts/' in n for n in names)
          and any('/'+version+'/' in n and re.search(r'/zfs[.]ko(?:[.](?:xz|gz|zst))?$',n) for n in names),
          'initrd sem suporte ZFS demonstrável.')


def verify_registered(f,actual=None,target=None,current=False):
    cfg=actual or f['boot']
    paths={}
    manifest={}
    check(set(cfg['entries'])=={uid for uid,disk in cfg['registered'].items() if disk},
          'ESP não verificada.')
    for uuid in sorted(cfg['entries']):
        check(cfg['versions'][uuid]==f['boot']['versions'][f['boot']['uuid'].upper()],
              'Versões divergentes entre ESP.')
        path=f['destination']+'-part2' if uuid==target else str(UUID_DIR/uuid)
        paths[uuid]=path
        if uuid!=target:
            run('fsck.fat','-n',path)
        manifest[uuid]=verify_files(path,f,reference=uuid==f['boot']['uuid'].upper())
        for version in cfg['versions'][uuid]:
            verify_initramfs(version)
    platform=platform_evidence(f,cfg,paths,current)
    return dict(files=manifest,platform=platform)


def unchanged_peers(baseline,observed):
    for uuid,old in baseline['files'].items():
        now=observed['files'].get(uuid,{})
        # A refresh can regenerate menu text. Its selection and every entry
        # are independently checked on each read. Binaries must remain pinned.
        binary=lambda values:{k:v for k,v in values.items() if not k.endswith(('.conf','.cfg'))}
        check(binary(old)==binary(now) and baseline['platform'][uuid]==observed['platform'].get(uuid),
              'ESP de origem alterada durante a sincronização.')


def final_boot(r,f,current=False):
    uuid=r['facts']['esp_uuid']
    actual=detect_boot(f['boot']['uuid'])
    check(actual==initialized(f,uuid),'Registo ESP incompleto.')
    online(f,r['facts']['new_guid'])
    verified_esp(f,uuid,actual)
    evidence=verify_registered(f,actual,uuid,current)
    unchanged_peers(r['facts']['baseline'],evidence)
    online(f,r['facts']['new_guid'])
    verified_esp(f,uuid,actual)
    return evidence


def reconcile(r):
    """Only observe storage. Never replay mutations on a status request."""
    ledger.writer_idle(r)
    f=current_fixed(r)
    event=r['events'][-1]
    check(event.get('exitCode') in (None,0),'Comando de escrita terminou com erro. Rever manualmente.')
    if r['phase']=='PREPARED':
        ledger.advance(r,'CANCELLED')
        return
    if r['phase']=='GPT_WRITING':
        parts,gpt=check_gpt(r['snapshot'])
        ledger.advance(r,'GPT_VERIFIED',gpt=gpt,newparts=[x['partuuid'] for x in parts])
    if r['phase'] in ('REPLACE_SUBMITTING','RESILVERING'):
        status=run('zpool','status','-P',f['topology']['pool'])
        transient=bool(re.search(r'resilver in progress|resilvering|^\s*replacing-[0-9]+\s',status,re.I|re.M))
        new=online(f,r['facts'].get('new_guid'),transient=transient)
        if transient:
            if r['phase']=='REPLACE_SUBMITTING':
                ledger.advance(r,'RESILVERING',new_guid=new)
            return
        ledger.advance(r,'ZFS_VERIFIED',new_guid=new)
    if r['phase']=='ZFS_VERIFIED':
        online(f,r['facts']['new_guid'])
        ledger.advance(r,'BOOT_PENDING' if f['profile']=='boot' else 'COMPLETE')
    if r['phase']=='ESP_FORMATTING':
        check(f['boot_id']==r['snapshot']['fixed']['boot_id'],'Resultado da formatação incerto após reinício.')
        record_format(r,f)
    if r['phase']=='BOOT_INITIALIZING':
        evidence=final_boot(r,f)
        ledger.advance(r,'BOOT_VERIFIED',evidence=evidence,verified_session=f['boot_id'])


def boot_phrase(f):
    return f['boot']['loader']+' '+f['target_ref']


def preboot(f):
    esp,part=boot_check(f)
    check(not part['fstype'] and not part['ro'] and not part['rm'],'ESP protegida ou com assinatura.')
    check(not run('wipefs','--no-act','--noheadings','--output','TYPE,OFFSET',esp),'Assinatura na ESP.')
    return esp,part


def next_action(r):
    f=current_fixed(r)
    phase=r['phase']
    if phase=='GPT_VERIFIED':
        check(f['boot_id']==r['snapshot']['fixed']['boot_id'],'Nova sessão após GPT. Rever manualmente.')
        parts,gpt=check_gpt(r['snapshot'])
        check(gpt==r['facts']['gpt'] and [x['partuuid'] for x in parts]==f['newparts'],'Partições divergentes.')
        return 'replace',phrase(r['snapshot']),f
    check(phase in ('BOOT_PENDING','ESP_FORMATTED'),
          'Resultado incerto. Rever manualmente.')
    online(f,r['facts']['new_guid'])
    check(verify_registered(f)==r['facts']['baseline'],'Origem de arranque alterada.')
    if phase=='BOOT_PENDING':
        preboot(f)
        return 'format',boot_phrase(f),f
    uuid=r['facts']['esp_uuid']
    verified_esp(f,uuid)
    return 'init','INIT '+boot_phrase(f),f


def boot_record(token,pool=None):
    valid(r'[0-9a-f]{32}',token)
    r=ledger.active()
    check(r and r['id']==token,'Registo de arranque em falta.')
    f=r['snapshot']['fixed']
    check(f['node']==NODE and (pool is None or f['topology']['pool']==pool),'Nó ou pool divergente.')
    return r


def observation(pool):
    try:
        return run('zpool','status','-P',pool)
    except (Stop,OSError,subprocess.TimeoutExpired):
        return tr('unknown')


def assessment(r,action):
    # No writer, retry or success transition is reachable through this path.
    ledger.writer_idle(r)
    check_tasks()
    f=current_fixed(r)
    t=f['topology']
    pool=t['pool']
    guard(f)
    healthy_bindings(f)
    session=f['boot_id']
    if action=='renew':
        check(r['phase']=='BOOT_VERIFIED' and ledger.active() is None,'Arranque indisponível.')
        uid=r['facts']['esp_uuid']
        actual=detect_boot(f['boot']['uuid'])
        expected=initialized(f,uid)
        check(dict(actual,versions=expected['versions'])==expected,'Registo de arranque alterado.')
        versions={u:actual['versions'][u] for u in f['boot']['versions']}
        f['boot']['versions']=versions
        online(f,r['facts']['new_guid'])
        verified_esp(f,uid,actual)
        evidence=verify_registered(f,actual,uid)
        check(evidence!=r['facts']['evidence'],'Evidência inalterada.')
        # Only versioned kernel changes. Never silently accept a changed
        # signer, bootloader, firmware binding or modified BIOS code.
        def invariant(manifest):
            return {u:{k:v for k,v in files.items() if not k.startswith('signer/') and
                    not k.endswith(('.conf','.cfg')) and not Path(k).name.startswith(('vmlinuz-','initrd.img-'))}
                    for u,files in manifest.items()}
        prior=r['facts']['evidence']
        check(evidence['platform']==prior['platform'] and
              invariant(evidence['files'])==invariant(prior['files']),'Bootloader alterado.')
        online(f,r['facts']['new_guid'])
        return dict(evidence=evidence,versions=versions,session=session)
    check(action=='close' and r['phase'] not in ledger.TERMINAL and ledger.active()==r and
          session!=r['snapshot']['fixed']['boot_id'],'Revisão após reinício obrigatória.')
    status=run('zpool','status','-P',pool)
    check(not re.search(r'resilver in progress|resilvering|replacing-|scrub in progress',status,re.I),
          'Operação em curso.')
    check(run('zpool','get','-Ho','value','guid',pool)==t['guid'],'Outra pool.')
    if t['old']['path'] in status.split():
        check(topology(pool)==t and r['phase'] in ('GPT_WRITING','GPT_VERIFIED','REPLACE_SUBMITTING'),
              'Topologia alterada.')
        result='original'
    else:
        online(f,r['facts'].get('new_guid'))
        result='replaced'
    check_tasks()
    guard(f)
    return dict(result=result,session=session,operator='root@pam',observation=key(status))


def offer_review(out,r,action,issue):
    try:
        observation=assessment(r,action)
    except (Stop,ValueError,OSError,subprocess.TimeoutExpired,ledger.JournalError,KeyError,StopIteration):
        return
    f=r['snapshot']['fixed']
    out.update(adminAction=action,token=r['id'],phrase=action.upper()+' '+f['target_ref'],
               source=f['origin']['serial'],target=f['target_ref'],keep=protected_ids(f)[0],
               protected=protected_view(f),sourceKind=f['origin']['kind'],targetKind=f['target_kind'],
               sourceInfo=r['snapshot'].get('sourceInfo',[]),targetInfo=r['snapshot'].get('targetInfo',[]))
    if issue:
        out['adminProof']=challenge(action,r['id'],[r,observation],LANG)


def administrative(data):
    with lock():
        r=ledger.read(data['token'])
        f=r['snapshot']['fixed']
        action=data['op']
        check(f['node']==NODE and f['topology']['pool']==data['pool'],'Nó ou pool divergente.')
        result=assessment(r,action)
        consume(data['proof'],action,r['id'],[r,result],LANG)
        confirm_serials(r['snapshot'],data['source'],data['target'])
        check(data['ack']=='1' and data['confirm']==action.upper()+' '+f['target_ref'],'Confirmação inválida.')
        if action=='renew':
            ledger.renew(r,**result)
        else:
            ledger.advance(r,'CLOSED_AFTER_REVIEW',review=result)
        audit_step(r['id'],action+' · root@pam')


def boot_report(out,r,issue):
    out.update(independent='PENDING',verified=list(r['facts']['evidence']['files']))
    if Path('/proc/sys/kernel/random/boot_id').read_text().strip()==r['facts']['verified_session']:
        offer_review(out,r,'renew',issue)
        return
    try:
        f=current_fixed(r)
        check(final_boot(r,f,current=True)==r['facts']['evidence'],'Evidência alterada.')
        out.update(sourceInfo=r['snapshot'].get('sourceInfo',[]),targetInfo=r['snapshot'].get('targetInfo',[]),source=f['origin']['serial'],target=f['target_ref'],phrase='BOOT '+f['target_ref'],
                   sourceKind=f['origin']['kind'],targetKind=f['target_kind'],
                   action='attest',token=r['id'],keep=protected_ids(f)[0],protected=protected_view(f))
        if issue:
            out['attestation']=challenge('attest',r['id'],[r,f],LANG)
    except (Stop,OSError,subprocess.TimeoutExpired) as exc:
        out.update(blocked=diagnostic(str(exc)),independent='REVIEW')
        offer_review(out,r,'renew',issue)


def attest(data):
    # Records an explicit root@pam statement only. Never dispatch a writer.
    with lock():
        check(ledger.active() is None,'Outra operação.')
        token=valid(r'[0-9a-f]{32}',data['token'])
        r=ledger.read(token)
        check(r['phase']=='BOOT_VERIFIED' and r['snapshot']['fixed']['node']==NODE,
              'Operação diferente.')
        f=current_fixed(r)
        check(f['topology']['pool']==data['pool'] and f['boot_id']!=r['facts']['verified_session'],
              'Reinício independente por confirmar.')
        consume(data['proof'],'attest',token,[r,f],LANG)
        confirm_serials(r['snapshot'],data['source'],data['target'])
        check(data['ack']=='1' and data['confirm']=='BOOT '+f['target_ref'],'Confirmação inválida.')
        check(final_boot(r,f,current=True)==r['facts']['evidence'],'Evidência alterada.')
        ledger.advance(r,'COMPLETE',operator_session=f['boot_id'])
        audit_step(token,'BOOT · root@pam')


def review(pool,issue=True):
    valid(POOL,pool)
    out=dict(node=NODE,pool=pool,lang=LANG,status='',ready=False,pending=False,
             readonly=not ledger.lab_enabled(BASE))
    out['observedAt']=int(time.time())
    # A busy worker holds the mutation lock. Journal reads remain available.
    try:
        with contextlib.ExitStack() as stack:
            try:
                stack.enter_context(lock())
                busy=False
            except Stop:
                busy=True
            r=ledger.active()
            if list(BASE.glob('*.boot')):
                out.update(pending=True,phase='LEGACY_REVIEW',blocked=tr('check'))
                return out
            if r is None:
                out.update(status=tr('busy') if busy else observation(pool),pending=busy)
                old=[x for x in ledger.records() if x['snapshot']['fixed']['topology']['pool']==pool]
                if old and not busy:
                    guid=run('zpool','get','-Ho','value','guid',pool)
                    old=[r for r in old if r['snapshot']['fixed']['topology']['guid']==guid
                         and r['snapshot']['fixed']['node']==NODE]
                    if not old:
                        return out
                    last=max(old,key=lambda x:(x['events'][-1]['at'],ledger.path_for(x['id']).stat().st_mtime_ns))
                    out.update(phase=last['phase'],operation=last['id'],historical=True,lastChange=last['events'][-1]['at'],
                               protected=protected_view(last['snapshot']['fixed']))
                    if last['phase']=='BOOT_VERIFIED':
                        boot_report(out,last,issue)
                    elif last['phase']=='COMPLETE' and last['snapshot']['fixed']['profile']=='boot':
                        out['independent']='OPERATOR_CONFIRMED' if last['facts'].get('operator_session') else 'LEGACY_UNVERIFIED'
                    if last['events'][-1].get('reason'):
                        out['execution']=last['events'][-1]['reason']
                return out
            p=r['snapshot']
            f=p['fixed']
            event=r['events'][-1]
            age=max(0,int(time.time())-event['at'])
            out.update(lastChange=event['at'],pending=True,operation=r['id'],phase=r['phase'],elapsed=age,
                       worker=event['worker'],running=busy,operationPool=f['topology']['pool'])
            if event.get('reason'):
                out['execution']=event['reason']
            elif r['phase'] in ledger.WRITING:
                state=event.get('execution','UNKNOWN')
                out['execution']='UNKNOWN' if state=='STARTED' and not busy else state
                out['exitCode']=event.get('exitCode')
            if f['topology']['pool']!=pool:
                out.update(blocked=tr('busy'),status=tr('check'))
                return out
            if busy:
                out.update(watch_status(r),workerState=worker_state(event['worker']))
                out.update(blocked=tr('busy'),status=tr('stalled') if out['monitor']=='STALLED'
                           else tr('busy') if age<STALL_SECONDS else tr('check'))
                if out.get('zfs'):
                    out['status']+='\n'+out['zfs']
                return out
            out.update(status=observation(pool),sourceInfo=p.get('sourceInfo',[]),targetInfo=p.get('targetInfo',[]),
                       source=f['origin']['serial'],target=f['target_ref'],keep=protected_ids(f)[0],protected=protected_view(f),
                       sourceKind=f['origin']['kind'],targetKind=f['target_kind'],boot=boot_label(f['boot']),espNotice=esp_notice(f['boot']),
                       esp=f['destination']+('-part2' if f['profile']=='boot' else ''))
            try:
                reconcile(r)
                # Reconciliation can prove the postcondition of an interrupted
                # write. Do not mix the previous command with the new phase.
                if r['phase']!=out['phase']:
                    out.pop('execution',None)
                    out.pop('exitCode',None)
                    event=r['events'][-1]
                    out.update(phase=r['phase'],lastChange=event['at'],elapsed=0,worker=event['worker'])
                if r['phase'] in ledger.TERMINAL:
                    out.update(pending=False,phase=r['phase'])
                    if r['phase']=='BOOT_VERIFIED':
                        out.update(independent='PENDING',verified=list(r['facts']['evidence']['files']))
                    return out
                if r['phase']=='RESILVERING':
                    out.update(phase=r['phase'],blocked=tr('busy'))
                    return out
                action,text,bound=next_action(r)
                out['action']=action
                if action=='replace':
                    out['esp']=f['destination']+'-part3'
                if out['readonly']:
                    out.update(blocked=tr('readonly'))
                    return out
                d=next(x for x in ls() if x['kname']==bound['device']['kname'])
                check(identity(d)==bound['device'],'Disco alterado.')
                out['targetInfo']=disk_details(d,aliases())
                out.update(ready=True,phrase=text)
                if issue:
                    out.update(token=r['id'],proof=challenge('boot',r['id'],[r,bound,action],LANG))
            except (Stop,OSError,subprocess.TimeoutExpired,StopIteration) as exc:
                out.update(blocked=diagnostic(str(exc)))
                if r['phase'] in ('GPT_WRITING','REPLACE_SUBMITTING','ESP_FORMATTING','BOOT_INITIALIZING'):
                    out['uncertain']=True
                event=r['events'][-1]
                if r['phase']=='BOOT_INITIALIZING' and event.get('execution')=='EXITED' and event['exitCode']!=0:
                    out.update(reviewOnly=True,token=r['id'],phrase='CHECK '+f['target_ref'])
                    if issue:
                        try:
                            out['reviewProof']=challenge('recheck',r['id'],[r,current_fixed(r)],LANG)
                        except (Stop,OSError,ValueError,subprocess.TimeoutExpired):
                            out.pop('reviewOnly',None)
                if not out.get('reviewProof'):
                    offer_review(out,r,'close',issue)
            out['phase']=r['phase']
            return out
    except (ledger.JournalError,ValueError,OSError,KeyError,Stop,subprocess.TimeoutExpired):
        out.update(pending=True,phase='NEEDS_REVIEW',blocked=tr('check'),ready=False)
        return out


def esp_backup(f,operation):
    """Capture the entire registered peer ESP before any refresh. No automatic restore."""
    import shutil
    scope=[]
    backups={}
    root=ledger.ROOT.parent/'disk-replace-wizard-esp'
    root.mkdir(mode=0o700,exist_ok=True)
    ledger.validate(root,True)
    disks=ls()
    for uuid in f['boot']['entries']:
        link='/dev/disk/by-uuid/'+valid(r'[A-F0-9]{4}-[A-F0-9]{4}',uuid)
        matches=[(d,p) for d in disks for p in d.get('children',[]) if '/dev/'+p['kname']==os.path.realpath(link)]
        check(len(matches)==1,'ESP divergente.')
        disk,p=matches[0]
        check(esp_identity(disk,p['partuuid'])==f['boot']['registered'][uuid] and
              not any(p.get('mountpoints') or []) and not p['ro'] and not p.get('children'),
              'ESP montada ou alterada.')
        size=p['size']
        check(0<size<=4*1024**3 and shutil.disk_usage(root).free>size+1024**3,'ESP sem espaço de reserva.')
        free=re.search(r'([0-9 ]+) bytes free',run('mdir','-i',link,'::/'))
        check(free and int(free[1].replace(' ',''))>=16*1024**2,'ESP sem espaço livre.')
        entry=writer_guard.capture(link,identity(disk),p)
        scope.append(entry)
        with os.fdopen(writer_guard.pin(entry),'rb') as source, tempfile.NamedTemporaryFile(dir=root,delete=False) as out:
            fcntl.flock(source,fcntl.LOCK_EX|fcntl.LOCK_NB)
            digest=hashlib.sha256()
            remaining=size
            while remaining:
                data=source.read(min(remaining,1024**2))
                check(data,'ESP truncada.')
                out.write(data)
                digest.update(data)
                remaining-=len(data)
            out.flush()
            os.fsync(out.fileno())
        name=operation+'-'+uuid+'-'+digest.hexdigest()+'.img'
        os.replace(out.name,root/name)
        ledger.sync_dir(root)
        backups[uuid]=name
    return dict(esp_scope=scope,esp_backups=backups)


def boot(token,web=None):
    with lock():
        lab_required()
        r=boot_record(token,web['pool'] if web else None)
        p=r['snapshot']
        reconcile(r)
        action,text,f=next_action(r)
        if web:
            consume(web['proof'],'boot',token,[r,f,action],LANG)
            confirm_serials(p,web['source'],web['target'])
            check(web['ack']=='1' and web['confirm']==text,'Confirmação de arranque inválida.')
        else:
            check(sys.stdin.isatty(),'É necessário terminal local interativo.')
            language(p['lang'])
            print(action, f['origin']['serial'], f['target_ref'], f['destination'], boot_label(f['boot']))
            print(esp_notice(f['boot']))
            confirm_serials(p,input(tr('source')+' > '),input(tr('target')+' > '))
            check(input(tr('type')+' '+text+' > ')==text,'Cancelado.')
        check(next_action(r)==(action,text,f),'Destino alterado.')
        if action=='replace':
            submit_replace(r)
            return
        check(verify_registered(f)==r['facts']['baseline'],'ESP de origem alterada.')
        if action=='format':
            esp,part=preboot(f)
            def before_format():
                online(f,r['facts']['new_guid'])
                check(preboot(f)==(esp,part),'Destino alterado.')
            write_step(r,'ESP_FORMATTING',esp,('proxmox-boot-tool','format',esp),before_format,part)
            run('udevadm','settle','--timeout=15')
            record_format(r,f)
        uuid=r['facts']['esp_uuid']
        esp,part=verified_esp(f,uuid)
        check(verify_registered(f)==r['facts']['baseline'],'ESP de origem alterada antes do init.')
        saved=esp_backup(f,r['id'])
        def before_init():
            check(verify_registered(f)==r['facts']['baseline'],'ESP de origem alterada.')
            online(f,r['facts']['new_guid'])
            check(verified_esp(f,uuid)==(esp,part),'ESP alterada.')
        mode=['grub'] if f['boot']['loader']=='GRUB' else []
        write_step(r,'BOOT_INITIALIZING',esp,('proxmox-boot-tool','init',esp,*mode),before_init,part,**saved)
        reconcile(r)
        check(r['phase']=='BOOT_VERIFIED','Inicialização pendente. Rever manualmente.')
        audit_step(r['id'],'ESP OK · '+boot_label(f['boot'])+' → '+tr('check'))


def choose(title,options):
    check(options,'Não há opções elegíveis.')
    print(title)
    for i,(_,label) in enumerate(options,1):
        print(f'  {i}. {label}')
    k=input('# · Enter = '+tr('cancel')+' > ')
    check(k.isdecimal() and 1<=int(k)<=len(options),'Cancelado.')
    return options[int(k)-1][0]


def wizard(preview=False):
    pools=[p for p in run('zpool','list','-H','-o','name').splitlines() if re.fullmatch(POOL,p)]
    pool=choose('1 / ZFS',[(p,p) for p in pools])
    t=topology(pool)
    leaf=choose('2 / '+tr('source'),[(t['old']['path'],t['old']['path']+' '+t['old']['state'])])
    inv=inventory(pool,leaf)
    check(inv['tag']==key([t,inv['origin']]),'Seleção desatualizada.')
    d=choose('3 / '+tr('target'),[(x,x['text']) for x in inv['choices']])
    result=plan(pool,leaf,d['path'],inv['tag'],d['tag'])
    print('\n4 / '+tr('preview')+'\n'+result['summary'])
    if preview or result['blocked']:
        if result['blocked']: print(result['blocked'])
        (BASE/result['token']).unlink()
        return
    if input(tr('next')+' · '+tr('type')+' ZFS · Enter = '+tr('cancel')+' > ')!='ZFS':
        return
    arm(result['token'])
    apply(result['token'],input(tr('execute')+' · '+tr('type')+' '+result['phrase']+' > '),
          result['source'],result['target'],'1')


def api():
    global WORKER
    data=json.load(sys.stdin)
    WORKER=data.pop('_worker','')
    if WORKER:
        valid(r'UPID:[A-Za-z0-9._:@!-]{1,250}',WORKER)
    language(data.get('lang','en'))
    check(data['node']==NODE,'Nó diferente.')
    op=data['op']
    confirmations={'pool','token','confirm','source','target','ack'}
    fields={'inventory':{'pool','leaf'},'plan':{'pool','leaf','dest','tag','choice'},
            'authorize':confirmations,'apply':confirmations|{'proof'},'status':{'pool'},
            'boot':confirmations|{'proof'},'attest':confirmations|{'proof'},'recheck':confirmations|{'proof'}}
    fields.update({action:confirmations|{'proof'} for action in ('renew','close')})
    check(op in fields and set(data)==(fields[op] | {'node','op','lang'}) and
          all(isinstance(v,str) for v in data.values()) and data['lang']==LANG,'Pedido inválido.')
    pool=valid(POOL,data['pool'])
    if op in ('renew','close'):
        administrative(data)
        return
    if op=='recheck':
        with lock():
            r=boot_record(data['token'],pool)
            ledger.writer_idle(r)
            event=r['events'][-1]
            check(r['phase']=='BOOT_INITIALIZING' and event.get('execution')=='EXITED' and
                  event['exitCode']!=0,'Revisão indisponível.')
            f=current_fixed(r)
            consume(data['proof'],'recheck',r['id'],[r,f],LANG)
            confirm_serials(r['snapshot'],data['source'],data['target'])
            check(data['ack']=='1' and data['confirm']=='CHECK '+f['target_ref'],'Confirmação inválida.')
            evidence=final_boot(r,f)
            ledger.advance(r,'BOOT_VERIFIED',evidence=evidence,verified_session=f['boot_id'],
                           reviewed_exit=event['exitCode'])
            audit_step(r['id'],'ESP · root@pam')
        return
    if op=='attest':
        attest(data)
        return
    if op=='inventory':
        out=inventory(pool,data['leaf'])
    elif op=='plan':
        out=plan(pool,data['leaf'],data['dest'],data['tag'],data['choice'],web=True)
    elif op=='authorize':
        out=authorize(data['token'],data['source'],data['target'],data['confirm'],data['ack'],pool,LANG)
    elif op=='status':
        out=review(pool)
    elif op=='boot':
        boot(data['token'],data)
        return
    else:
        apply(data['token'],data['confirm'],data['source'],data['target'],data['ack'],LANG,data['proof'],pool)
        return
    print(json.dumps(out))


def main():
    parser=argparse.ArgumentParser(description='Disk Replace Wizard')
    parser.add_argument('--lang',default=None)
    parser.add_argument('action',choices=['wizard','preview','arm','boot','api','cancel','status'],default='wizard',nargs='?')
    parser.add_argument('token',nargs='?',default='')
    args=parser.parse_args()
    language(args.lang or default_locale())
    check(os.geteuid()==0,'É necessário root.')
    os.umask(0o077)
    BASE.mkdir(mode=0o700,exist_ok=True)
    check(not BASE.is_symlink() and BASE.stat().st_uid==0 and not BASE.stat().st_mode & 0o077,
          'Diretório de execução inseguro.')
    for file in BASE.iterdir():
        if re.fullmatch(r'(?:[0-9a-f]{32}(\.ok)?|[0-9a-f]{48}\.web)',file.name) and time.time()-file.stat().st_mtime>TTL+60:
            file.unlink(missing_ok=True)
    if args.action=='status':
        status=review(args.token,issue=False)
        for k in ('proof','token'): status.pop(k,None)
        print(json.dumps(status,ensure_ascii=False,indent=2))
    elif args.action=='cancel':
        valid(r'[0-9a-f]{32}',args.token)
        with lock():
            for suffix in ('','.ok'):
                (BASE/(args.token+suffix)).unlink(missing_ok=True)
        print(tr('cancel')+' · '+args.token+' · '+tr('check'))
    elif args.action=='api':
        api()
    elif args.action in ('wizard','preview'):
        wizard(args.action=='preview')
    elif args.action=='boot':
        boot(args.token)
    else:
        arm(args.token)


if __name__=='__main__':
    try:
        main()
    except (Exception, KeyboardInterrupt) as e:
        msg=str(e) or 'Cancelado.'
        audit(['stop',diagnostic(msg)])
        print(diagnostic(msg),file=sys.stderr)
        sys.exit(1)
