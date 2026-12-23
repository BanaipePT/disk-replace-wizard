#!/usr/bin/python3 -I
"""Disk Replace Wizard • Substituição assistida. Apenas Python standard, sem servidor próprio."""
import argparse
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import socket
import stat
import subprocess
import sys
import syslog
import tempfile
import time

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
    # The unabridged low-level diagnostic stays in the local journal.
    categories=[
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


def run(*args, write=False):
    # No shell expansion, prompts, arbitrary environment or automatic retries.
    p = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True,
                       encoding='utf8', errors='replace', env=ENV,
                       timeout=None if write else 25)
    check(p.returncode == 0, f'{args[0]} ({p.returncode}) ' + (p.stderr or p.stdout)[-800:])
    if args==('proxmox-boot-tool','status'):
        return (p.stdout+'\n'+p.stderr).strip()
    return p.stdout.strip()


def audit(msg):
    syslog.syslog(syslog.LOG_NOTICE, 'disk-replace-wizard ' + json.dumps(msg, ensure_ascii=True))


def rows(status):
    check('config:' in status and 'errors:' in status, 'Formato de zpool status desconhecido.')
    check('errors: No known data errors' in status, 'Pool com erros de dados.')
    check(not re.search(r'in progress|resilvering|repairing|paused|rebuilding|expanding', status, re.I),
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
    check(a == rows(run('zpool', 'status', '-P', pool)) and len(a) == len(b),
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
    cols = 'KNAME,TYPE,MAJ:MIN,SIZE,MODEL,SERIAL,WWN,VENDOR,REV,TRAN,HCTL,ROTA,LOG-SEC,PHY-SEC,RO,RM,MOUNTPOINTS,FSTYPE,LABEL,UUID,PARTUUID,PARTTYPE,PTTYPE,START'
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


def protected_ids(f):
    return [identifier(d,peer['path'].removesuffix('-part3'))[1] for d,peer in zip(f['source'],f['topology']['peers'])]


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
    owners=[x for x in disks if x['type']=='disk' and
            any(links.get(k) in paths(x) for k in (base,leaf))]
    if owners:
        check(len(owners)==1,'Série de origem ambígua.')
        d=owners[0]
        checkid(d,disks)
        check(all(k not in links or links[k] in paths(d) for k in (base,leaf)),'Série divergente.')
        if base.startswith(PREFIX+'ata-') and known(d['serial']):
            check(base.endswith('_'+d['serial']),'Série de origem divergente.')
        kind,value=identifier(d,base) if known(d.get('serial')) or known(d.get('wwn')) else ('ZFS GUID',t['old']['guid'])
        return dict(serial=value,kind=kind,via='lsblk' if kind!='ZFS GUID' else 'ZFS',identity=identity(d))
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
    check(not any(d.get('serial')==sn for d in disks),'Série antiga presente noutro disco.')
    return dict(serial=sn,kind='serial',via='ZFS by-id')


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
            if any(links.get(m['path']) in paths(d) for group in t['groups'] for m in group['leaves']):
                continue
            for name in names:
                try:
                    kind,ref=identifier(d,name)
                except Stop:
                    continue
                if ref!=origin['serial']:
                    choices.append(dict(path=name,kind=kind,serial=ref,wwn=d['wwn'],text=display(d,ref),
                                        details=disk_details(d,links),tag=key(d | identity(d))))
                    break
        except Stop:
            continue
    info=[('ZFS',pool),('GUID',t['old']['guid']),('ZFS',t['old']['state']),('VDEV',leaf),
          (label(origin['kind']),origin['serial']),('ID',origin['via'])]
    if 'identity' in origin:
        info+=disk_details(next(x for x in disks if x['kname']==origin['identity']['kname']),links)
    else:
        info+=[('Linux','—'),('WWN','—')]
    return dict(node=NODE,pool=pool,old=leaf,state=t['old']['state'],origin=origin,details=info,
                tag=key([t,origin]),choices=choices,lang=LANG)


def usage(d, links):
    names = paths(d)
    ids = {n for n,real in links.items() if real in names}
    ids.update(names)
    for x in desc(d):
        check(x['type'] in ('disk','part') and not x['ro'] and not x['rm'] and
              not any(x.get('mountpoints') or []), 'Montado, removível, protegido ou com dependências.')
        check(not any(Path('/sys/class/block',x['kname'],'holders').iterdir()), 'Dispositivo com dependências.')
        check(x.get('fstype') in (None,'','ufs'), 'Assinatura protegida ou desconhecida.')
        ids.update(str(x[k]) for k in ('uuid','partuuid') if x.get(k))
    for folder in ('by-path','by-uuid','by-partuuid','by-label','by-partlabel'):
        for p in Path('/dev/disk',folder).glob('*'):
            if os.path.realpath(p) in names:
                ids.add(str(p))
    ids.update(x for x in (d['serial'],d['wwn']) if known(x))
    for x in desc(d):
        if x.get('label'):
            ids.add('LABEL='+x['label'])
    configs = [Path('/etc/fstab'),Path('/proc/swaps'),Path('/etc/pve/storage.cfg')]
    configs += [p for p in map(Path,('/etc/crypttab','/etc/kernel/proxmox-boot-uuids','/etc/pve/ceph.conf')) if p.exists()]
    for folder in ('qemu-server','lxc'):
        directory=Path('/etc/pve/local',folder)
        check(directory.is_dir(), 'pmxcfs indisponível.')
        configs.extend(directory.glob('*.conf'))
    for p in configs:
        data=p.read_text()
        check(not any(n in data for n in ids), 'Referência em '+str(p))
        for ref in re.findall(r'/dev/[^,\s;"\']+', data):
            check(os.path.realpath(ref) not in names, 'Referência indireta em '+str(p))
    status=run('zpool','status','-LP')
    check('config:' in status, 'Não foi possível verificar as pools.')
    for line in status.splitlines():
        bits=line.split()
        if bits and bits[0].startswith('/dev/'):
            check(os.path.realpath(bits[0]) not in names, 'Membro de uma pool.')
    # Refuse raw handles (including QEMU) and check exclusive block access.
    for proc in Path('/proc').iterdir():
        if not proc.name.isdigit():
            continue
        try:
            for fd in (proc/'fd').iterdir():
                try:
                    check(os.readlink(fd) not in names, 'Disco aberto por PID '+proc.name)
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


def detect_boot(uuid,extra=None):
    report=run('proxmox-boot-tool','status')
    mode,secure=firmware()
    headers=re.findall(r'(?im)^\s*System currently booted with (legacy bios|uefi)\s*$',report)
    expected='uefi' if mode=='UEFI' else 'legacy bios'
    check(len(headers)==1 and headers[0].lower()==expected,'Firmware e modo de arranque divergentes.')
    entries={}
    for line in report.splitlines():
        if 'is configured with:' not in line.lower():
            continue
        match=re.fullmatch(r'([A-F0-9]{4}-[A-F0-9]{4}) is configured with:\s*(grub|uefi)\s*\(versions:\s*([^()]+)\)',line.strip(),re.I)
        check(match and match[3].strip(),'Configuração de arranque ambígua ou sem kernel.')
        ident=match[1].upper()
        check(ident not in entries,'ESP duplicada.')
        entries[ident]=match[2].lower()
    check(uuid and uuid.upper() in entries and len(set(entries.values()))==1,
          'ESP não registada ou com configurações mistas.')
    if extra:
        check(extra.upper()!=uuid.upper() and extra.upper() in entries,'UUID novo não registado.')
    loader='GRUB' if entries[uuid.upper()]=='grub' else 'systemd-boot'
    check(loader=='GRUB' or (mode=='UEFI' and secure is False),'Arranque incompatível com Secure Boot ou BIOS.')
    return dict(mode=mode,loader=loader,secure=secure,uuid=uuid,entries=entries)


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
        return 'boot',detect_boot(parts[1]['uuid'])
    check(all(not re.search(r'-part\d+$',x['path']) for x in [t['old']]+t['peers']),
          'Pools de dados exigem membros de disco inteiro.')
    return 'data',''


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
    check(origin['serial']!=target_ref,'Série de origem igual ao destino.')
    check(links[dest]=='/dev/'+d['kname'], 'O destino deve ser um disco inteiro.')
    for group in t['groups']:
        for member in group['leaves']:
            check(member['path']!=dest and not member['path'].startswith(dest+'-part')
                  and links.get(member['path']) not in paths(d), 'Destino já pertence à pool.')
            if member['state']=='ONLINE':
                physical(member['path'])
    peers=[physical(x['path']) for x in t['peers']]
    check(len({p['kname'] for p in peers})==len(peers), 'Origens ambíguas.')
    profile,report=source_profile(t,peers)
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
        check(profile=='boot' and layout(d)==layout(peers[0]) and d['pttype']=='gpt',
              'GPT final divergente.')
        used={x['partuuid'] for x in peers[0]['children']}
        new={x['partuuid'] for x in d['children']}
        check(len(new)==3 and None not in new and not used & new, 'GUIDs de partição inválidos.')
        for i,part in enumerate(sorted(d['children'],key=lambda x:x['start']),1):
            check(links.get(dest+'-part'+str(i))=='/dev/'+part['kname'], 'Ligação de partição incorreta.')
    fixed=dict(origin=origin,target_kind=target_kind,target_ref=target_ref,node=NODE,boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
               topology=t,source=[identity(x) for x in peers],source_gpt=layout(peers[0]),
               source_parts=[x.get('partuuid') for x in peers[0].get('children',[])],
               destination=dest,device=identity(d),profile=profile,boot=report)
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
    lines+=['',tr('erase')]
    if f['profile']=='boot':
        lines += ['GPT → GUID → ZFS part3 → ONLINE → '+boot_label(f['boot']),tr('boot')]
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
    return dict(token=token,summary=summary(p),phrase=phrase(p),lang=LANG,node=NODE,pool=pool,boot=boot_label(p['fixed']['boot']),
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
    audit(['arm',token,source,target,p['fixed']['destination']])
    print('OK · 1× · TTL 10 min')


def confirm_serials(p,source,target):
    f=p['fixed']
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


def execute(p,token):
    f=p['fixed']
    t=f['topology']
    dest=f['destination']
    args=(t['pool'],t['old']['path'],dest)
    check(inspect(*args)=={k:p[k] for k in ('fixed','before','signatures')},'Alteração após simulação. Não foi iniciada a escrita.')
    if f['profile']=='boot':
        with tempfile.TemporaryDirectory(dir=BASE) as folder:
            backup=folder+'/origem.gpt'
            src=t['peers'][0]['path'].removesuffix('-part3')
            check(os.path.realpath(src)=='/dev/'+f['source'][0]['kname'],'Origem divergente.')
            run('sgdisk','--backup='+backup,src)
            check(inspect(*args)=={k:p[k] for k in ('fixed','before','signatures')},'O inventário mudou antes da cópia.')
            audit_step(token,'GPT · '+tr('target')+' '+dest)
            guard(f)
            run('sgdisk','--load-backup='+backup,'--randomize-guids',dest,write=True)
        guard(f)
        run('blockdev','--rereadpt',dest)
        run('udevadm','settle','--timeout=15')
        actual=inspect(*args,after=p)
        dest+='-part3'
        partition=sorted(actual['before']['children'],key=lambda x:x['start'])[2]
        check(not partition.get('fstype'),'Assinatura na nova partição ZFS.')
    check(topology(t['pool'])==t,'Última verificação da pool falhou.')
    if f['profile']=='boot':
        check(os.path.realpath(dest)=='/dev/'+partition['kname'],'Partição trocada antes do replace.')
    audit_step(token,tr('replace')+' · GUID '+t['old']['guid']+' → '+dest)
    guard(f)
    run('zpool','replace',t['pool'],t['old']['guid'],dest,write=True)
    final=run('zpool','status','-P',t['pool'])
    check(any(line.split() and line.split()[0] in {dest,dest+'-part1'} for line in final.splitlines()),
          'Replace aceite, mas o novo caminho não aparece no estado. Inspecionar manualmente e não repetir.')
    audit_step(token,'ZFS OK · zpool status -P '+t['pool'])
    if f['profile']=='boot':
        p['fixed']['newparts']=[x['partuuid'] for x in sorted(actual['before']['children'],key=lambda x:x['start'])]
        save(BASE/(token+'.boot'),p)
        print('ONLINE → '+boot_label(f['boot'])+' → '+(tr('status')+' / ESP' if p.get('channel')=='web' else 'disk-replace-wizard boot '+token))


@contextlib.contextmanager
def lock():
    with (BASE/'lock').open('a') as f:
        try:
            fcntl.flock(f,fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Stop('Outra operação está em curso.')
        yield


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
        verify(p,source,target,confirm,ack)
        check(inspect(pool,t['old']['path'],f['destination'])=={k:p[k] for k in ('fixed','before','signatures')},
              'Inventário alterado.')
        check(load(token)==p,'Plano alterado.')
        proof=challenge('apply',token,p,lang)
        audit(['authorize-web',NODE,pool,source,target])
        return dict(node=NODE,pool=pool,old=t['old']['path'],lang=lang,proof=proof,token=token,
                    source=source,target=target,boot=boot_label(f['boot']),dest=f['destination'])


def apply(token,confirm,source,target,ack,web_lang=None,proof=None,pool=None):
    with lock():
        web=web_lang is not None
        p=load(token,not web)
        f=p['fixed']
        check(p['channel']==('web' if web else 'cli'),'Canal de autorização divergente.')
        if web:
            check(web_lang==p['lang'] and f['node']==NODE and f['topology']['pool']==pool,'Idioma ou nó alterado.')
            consume(proof,'apply',token,p,web_lang)
        verify(p,source,target,confirm,ack)
        if not web:
            (BASE/(token+'.ok')).unlink()
        (BASE/token).unlink()
        audit(['inicio',token,f['node'],f['topology']['guid'],f['topology']['old'],f['destination'],f['device']])
        execute(p,token)


def boot_check(f):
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
    check(src is not None and identity(src)==peer and layout(src)==f['source_gpt'],'Origem saudável alterada.')
    checkid(src,disks)
    original=sorted(src['children'],key=lambda x:x['start'])
    check(original[1]['uuid']==f['boot']['uuid'] and original[1]['fstype']=='vfat' and
          os.path.realpath(t['peers'][0]['path'])=='/dev/'+original[2]['kname'] and
          [x.get('partuuid') for x in src['children']]==f['source_parts'],'ESP de origem divergente.')
    check(detect_boot(f['boot']['uuid'])==f['boot'],'Modo de arranque alterado.')
    d=next(x for x in disks if x['kname']==f['device']['kname'])
    checkid(d,disks)
    check(identity(d)==f['device'] and layout(d)==f['source_gpt'],'Geometria ou identidade diferente.')
    parts=sorted(d['children'],key=lambda x:x['start'])
    check([x['partuuid'] for x in parts]==f['newparts'],'Partições alteradas desde o replace.')
    esp=dest+'-part2'
    check(os.path.realpath(esp)=='/dev/'+parts[1]['kname'] and
          os.path.realpath(dest+'-part3')=='/dev/'+parts[2]['kname'] and
          not any(parts[1]['mountpoints'] or []) and not parts[1].get('children') and
          parts[1]['partuuid'] not in f['source_parts'], 'ESP não corresponde ao destino.')
    with exclusive(esp):
        pass
    return esp,parts[1]


def boot_record(token,pool=None):
    valid(r'[0-9a-f]{32}',token)
    file=BASE/(token+'.boot')
    check(file.is_file() and not file.is_symlink(),'Registo de arranque em falta.')
    p=json.loads(file.read_text())
    f=p['fixed']
    check(f['node']==NODE and (pool is None or f['topology']['pool']==pool),'Nó ou pool divergente.')
    return p


def boot_phrase(f):
    return f['boot']['loader']+' '+f['target_ref']


def preboot(f):
    esp,part=boot_check(f)
    check(not part['fstype'] and not part['ro'] and not part['rm'],'ESP protegida ou com assinatura.')
    check(not run('wipefs','--no-act','--noheadings','--output','TYPE,OFFSET',esp),'Assinatura na ESP.')
    return esp,part


def review(pool):
    valid(POOL,pool)
    status=run('zpool','status','-P',pool)
    out=dict(node=NODE,pool=pool,lang=LANG,status=status,ready=False,pending=False)
    with lock():
        found=[]
        for path in BASE.glob('*.boot'):
            p=boot_record(path.stem)
            if p['fixed']['topology']['pool']==pool:
                found.append((path.stem,p))
        if not found:
            return out
        check(len(found)==1,'Arranques pendentes ambíguos.')
        token,p=found[0]
        f=p['fixed']
        out.update(sourceInfo=p['sourceInfo'],targetInfo=p['targetInfo'])
        out.update(pending=True,source=f['origin']['serial'],target=f['target_ref'],
                   keep=protected_ids(f)[0],sourceKind=f['origin']['kind'],targetKind=f['target_kind'],boot=boot_label(f['boot']),esp=f['destination']+'-part2')
        try:
            preboot(f)
        except (Stop,OSError) as exc:
            out['blocked']=diagnostic(str(exc))
            audit(['boot-wait',str(exc)])
            return out
        current=next(x for x in ls() if x['kname']==f['device']['kname'])
        check(identity(current)==f['device'],'Disco alterado.')
        out['targetInfo']=disk_details(current,aliases())
        out.update(ready=True,token=token,proof=challenge('boot',token,p,LANG),phrase=boot_phrase(f))
        return out


def boot(token,web=None):
    with lock():
        record=boot_record(token,web['pool'] if web else None)
        f=record['fixed']
        if web:
            consume(web['proof'],'boot',token,record,LANG)
            confirm_serials(record,web['source'],web['target'])
            check(web['ack']=='1' and web['confirm']==boot_phrase(f),'Confirmação de arranque inválida.')
        else:
            check(sys.stdin.isatty(),'É necessário terminal local interativo.')
            language(record['lang'])
        esp,part=preboot(f)
        print(tr('esp')+'  '+esp+'   [ '+f['target_ref']+' ]   '+boot_label(f['boot'])+' · '+tr('boot'))
        text=boot_phrase(f)
        if not web:
            check(input(tr('type')+' '+text+' > ')==text,'Cancelado.')
        check(preboot(f)==(esp,part),'Destino alterado.')
        audit_step(token,'ESP · '+tr('target')+' '+esp)
        guard(f)
        print(run('proxmox-boot-tool','format',esp,write=True))
        run('udevadm','settle','--timeout=15')
        esp2,new=boot_check(f)
        check(esp==esp2 and new['partuuid']==part['partuuid'] and new['fstype']=='vfat' and
              new['uuid'] and new['uuid'].upper() not in f['boot']['entries'],'Falhou a validação da nova ESP.')
        audit_step(token,boot_label(f['boot'])+' · '+esp)
        guard(f)
        mode=['grub'] if f['boot']['loader']=='GRUB' else []
        print(run('proxmox-boot-tool','init',esp,*mode,write=True))
        after=detect_boot(f['boot']['uuid'],new['uuid'])
        expected=dict(f['boot']['entries'])
        expected[new['uuid'].upper()]=expected[f['boot']['uuid'].upper()]
        check(after==dict(f['boot'],entries=expected),'Modo ou ESP divergente após inicialização.')
        print(boot_label(after),new['uuid'])
        (BASE/(token+'.boot')).unlink()
        audit_step(token,'ESP OK · '+boot_label(after)+' → '+tr('check'))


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
    if preview:
        (BASE/result['token']).unlink()
        return
    if input(tr('next')+' · '+tr('type')+' ZFS · Enter = '+tr('cancel')+' > ')!='ZFS':
        return
    arm(result['token'])
    apply(result['token'],input(tr('execute')+' · '+tr('type')+' '+result['phrase']+' > '),
          result['source'],result['target'],'1')


def api():
    data=json.load(sys.stdin)
    language(data.get('lang','en'))
    check(data['node']==NODE,'Nó diferente.')
    op=data['op']
    confirmations={'pool','token','confirm','source','target','ack'}
    fields={'inventory':{'pool','leaf'},'plan':{'pool','leaf','dest','tag','choice'},
            'authorize':confirmations,'apply':confirmations|{'proof'},'status':{'pool'},
            'boot':confirmations|{'proof'}}
    check(op in fields and set(data)==(fields[op] | {'node','op','lang'}) and
          all(isinstance(v,str) for v in data.values()) and data['lang']==LANG,'Pedido inválido.')
    pool=valid(POOL,data['pool'])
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
    parser.add_argument('action',choices=['wizard','preview','arm','boot','api','cancel'],default='wizard',nargs='?')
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
    if args.action=='cancel':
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
        audit(['stop',diagnostic(msg),msg])
        print(diagnostic(msg),file=sys.stderr)
        sys.exit(1)
