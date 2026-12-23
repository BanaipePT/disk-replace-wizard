#!/usr/bin/env bash
# Hosted CI only. Create a disposable, uncached mirror exclusively on new regular files.
set -euo pipefail
[[ ${GITHUB_ACTIONS:-} == true && ${RUNNER_ENVIRONMENT:-} == github-hosted ]]
sudo modprobe zfs
sudo /usr/bin/python3 -I -B - <<'PY'
import hashlib,secrets,sys,tempfile
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path.cwd()))
import replacement as z
with tempfile.TemporaryDirectory() as tmp:
    pool='drw'+secrets.token_hex(10)
    old,healthy,target,control=[str(Path(tmp)/n) for n in ('old','healthy','new','control')]
    for name in (old,healthy,target,control):
        with open(name,'xb') as f:
            f.truncate(128*1024**2)
    def zp(*args):
        return z.run('zpool',*args)
    def untouched(name):
        with open(name,'rb') as f:
            return all(not any(chunk) for chunk in iter(lambda:f.read(1<<20),b''))
    mount=Path(tmp)/'contents'
    def digest(path):
        with open(path,'rb') as stream:
            return hashlib.file_digest(stream,'sha256').digest()
    original_control=digest(control)
    zp('create','-o','cachefile=none','-O','primarycache=metadata','-O','mountpoint='+str(mount),pool,'mirror',old,healthy)
    try:
        guid=zp('get','-Ho','value','guid',pool)
        assert mount.is_mount()
        sentinel=mount/'sentinel'
        sentinel.write_bytes(secrets.token_bytes(4*1024*1024))
        zp('sync',pool)
        expected=digest(sentinel)
        zp('offline',pool,old)
        # Adapt only path admission for file-backed vdevs. Use actual status and GUIDs.
        with patch.object(z,'stable',side_effect=lambda n:n in (old,healthy,target)):
            before=z.topology(pool)
            assert before['old']['path']==old and before['peers'][0]['path']==healthy
            zp('online',pool,old)
            try:
                z.topology(pool)
            except z.Stop:
                pass
            else:
                raise AssertionError('Stale degraded topology accepted')
            assert untouched(target)
            zp('wait','-t','resilver',pool)
            zp('offline',pool,old)
            assert z.topology(pool)==before
        assert zp('get','-Ho','value','guid',pool)==guid
        zp('replace',pool,before['old']['guid'],target)
        zp('wait','-t','replace',pool)
        zp('wait','-t','resilver',pool)
        final=z.rows(zp('status','-P',pool))
        assert {x[1] for x in final[2:]}=={healthy,target} and all(x[2]=='ONLINE' for x in final),final
        assert not untouched(target) and untouched(control)
        assert digest(sentinel)==expected and digest(control)==original_control
        # Read the same data with only the newly attached leaf online.
        zp('offline',pool,healthy)
        assert digest(sentinel)==expected
        zp('online',pool,healthy)
        zp('wait','-t','resilver',pool)
        assert digest(sentinel)==expected and digest(control)==original_control
        print('Live file mirror changed externally, stale topology rejected, selected leaf replaced, control unchanged.')
    finally:
        if zp('get','-Ho','value','guid',pool)==guid:
            zp('destroy',pool)
PY
