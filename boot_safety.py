"""Read-only evidence for supported x86 boot configurations. No loader code is evaluated."""
import hashlib
from pathlib import Path
import re
import stat
import tempfile


def grub_default(config, allowed):
    # Only an unambiguous static selection is supported. Never execute GRUB.
    lines=[x.strip() for x in config.splitlines() if x.strip() and not x.lstrip().startswith('#')]
    if any(re.match(r'(submenu|configfile|source|load_env|normal|chainloader)\b',x) for x in lines):
        return False
    selectors=[x for x in lines if re.search(r'\bdefault\s*=',x)]
    if not selectors:
        index=0
    elif len(selectors)==1 and (m:=re.fullmatch(r'set\s+default=(?:"(\d{1,4})"|\'(\d{1,4})\'|(\d{1,4}))',selectors[0])):
        index=int(next(v for v in m.groups() if v))
    else:
        return False
    entries=re.findall(r'(?ms)^\s*menuentry\s+[^\n]*\{\s*$\n(.*?)^\s*\}\s*$',config)
    if len(entries)!=sum(bool(re.match(r'menuentry\b',x)) for x in lines) or index>=len(entries):
        return False
    # Only plain, static menu entries. Never silently ignore a device selector,
    # an indirect source, a shell command or a change to the GRUB root.
    if any(not re.fullmatch(r'''(?:set\s+timeout=\d{1,4}|set\s+default=["']?\d+["']?|menuentry\s+["'][^"'{};$]+["']\s*\{|\}|(?:linux|linuxefi|initrd|initrdefi)\s+[^;&|$\\`{}<>]+)''',line) for line in lines):
        return False
    body=entries[index]
    if re.search(r'(?m)^\s*(if|else|exit|return|halt|reboot|chainloader)\b',body):
        return False
    return allowed('menuentry "selected" {\n'+body+'\n}\n')


def systemd_default(config, names, expected):
    # Forbid automatic selection from an unknown entry, a wildcard with
    # multiple matches, or a remembered entry outside the verified set.
    import fnmatch
    values=[]
    for line in config.splitlines():
        bits=line.strip().split()
        if bits and bits[0].lower()=='default':
            if len(bits)!=2: return False
            values.append(bits[1].casefold())
    if len(values)>1 or (values and values[0].startswith('@')): return False
    matches={name for name in names if fnmatch.fnmatchcase(name,values[0] if values else '*')}
    return bool(matches) and matches<=expected and names==expected


def bios(disk,part,check,start=None):
    # Read only boot code, excluding the disk signature and partition table.
    with open(disk,'rb',buffering=0) as f:
        mbr=f.read(512)
    with open(part,'rb',buffering=0) as f:
        core=f.read(1024*1024)
    check(len(mbr)==512 and mbr[510:]==b'\x55\xaa' and b'GRUB' in mbr[:440],
          'GRUB MBR inválido.')
    sector=int.from_bytes(mbr[92:100],'little')
    check(mbr[0] in (0xeb,0xe9) and sector>0 and (start is None or start==sector)
          and len(set(mbr[:440]))>=32,'Referência GRUB inválida.')
    check(len(core)>=4096 and len(set(core[:512]))>12 and len(set(core[512:4096]))>32,
          'GRUB EF02 inválido.')
    return hashlib.sha256(mbr[:440]+core).hexdigest()


def nvram(report,partuuid,paths,check,require_current=False,geometry=None):
    def field(name):
        hits=re.findall(r'(?im)^'+name+r':\s*([a-f0-9,]+)[ \t]*$',report)
        check(len(hits)<=1,'UEFI ambíguo.')
        return hits[0].upper() if hits else ''
    order=field('BootOrder').split(',')
    check(all(re.fullmatch('[0-9A-F]{4}',x) for x in order) and len(set(order))==len(order),
          'BootOrder inválido.')
    entries={}
    for line in report.splitlines():
        match=re.match(r'(?i)^Boot([0-9a-f]{4})\*.*?HD\(\d+,GPT,([a-f0-9-]+),[^)]*\)/File\(([^)]+)\)',line)
        if match:
            number,guid,path=match.groups()
            check(number.upper() not in entries,'UEFI duplicada.')
            if geometry and guid.lower()==partuuid.lower():
                hd=re.search(r'(?i)HD\((\d+),GPT,[a-f0-9-]+,(0x[0-9a-f]+|[0-9]+),(0x[0-9a-f]+|[0-9]+)\)',line)
                check(hd and tuple(int(x,0) for x in hd.groups())==geometry,'Geometria EFI divergente.')
            entries[number.upper()]=(guid.lower(),path.replace('\\','/').lower())
    expected={(partuuid.lower(),p.lower()) for p in paths}
    valid=[n for n in order if entries.get(n) in expected]
    check(valid,'UEFI sem entrada ativa para a ESP.')
    if require_current:
        check(field('BootCurrent') in valid,'BootCurrent divergente.')
    return valid,field('BootNext')


TRUST=Path('/etc/disk-replace-wizard/trust')


def signed(run,check,role,data):
    # Administrator-provisioned X.509 signer certificates, never copied from
    # the candidate image. No enrollment, key generation or firmware changes.
    cert=TRUST/(role+'.pem')
    for path in (TRUST.parent,TRUST,cert):
        st=path.lstat()
        check(st.st_uid==0 and not st.st_mode & 0o022 and
              (stat.S_ISREG(st.st_mode) if path==cert else stat.S_ISDIR(st.st_mode)),
              'Certificado de arranque não protegido.')
    with tempfile.TemporaryDirectory() as folder:
        image=Path(folder)/'image.efi'
        image.write_bytes(data)
        result=run('sbverify','--cert',str(cert),str(image))
        check('Signature verification OK' in result.splitlines(),'Assinatura de arranque inválida.')
    return hashlib.sha256(cert.read_bytes()).hexdigest()
