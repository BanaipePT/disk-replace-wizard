'use strict';
const vm=require('node:vm');
const fs=require('node:fs');
const assert=require('node:assert/strict');
const test=require('node:test');
const leaf='/dev/disk/by-id/ata-OLD-part3';
const dest='/dev/disk/by-id/ata-New';
const catalog=require('../locales.json');
const token='9'.repeat(32);
const old='DEMOOLD0001',target='DEMONEW0003',good='DEMOGOOD002';
function setup(cookie='pt',defaultLang='en',lang='pt') {
    const t=catalog[lang];
    const state={cookie};
    const handles=[],requests=[],alerts=[];
    let tick, btn, statusBtn;
    const rec={name:leaf,state:'REMOVED',get(k){return this[k];}};
    const tree={getSelectionModel:()=>({getSelection:()=>[rec]}),addDocked:c=>{btn=c.items[0];statusBtn=c.items[1];}};
    const win={$className:'Proxmox.window.ZFSDetail',nodename:'lab-01',zpool:'rpool',down:()=>tree};
    const Ext={
        util:{Cookies:{get:()=>state.cookie}},Msg:{confirm:(title,text,fn)=>{state.confirm=fn;},alert:(t,m)=>alerts.push(m)},String:{htmlEncode:s=>s.replaceAll('<','&lt;')},
        ComponentQuery:{query:()=>[win]},
        create:(type,cfg)=>{
            const item={...cfg,update(html){this.html=html;},setFieldLabel(s){this.fieldLabel=s;},type,on(k,fn){this.changed=fn;},show(){this.hidden=false;},
                hide(){this.hidden=true;},close(){this.destroyed=true;},
                getValue(){return this.value;}, setValue(v){this.value=v; this.changed?.();},
                setLoading(){},setDisabled(v){this.disabled=v;}};
            handles.push(item);return item;
        },
    };
    const Proxmox={defaultLang,Utils:{API2Request:r=>requests.push(r)}};
    const window={Ext,Proxmox,setInterval:f=>{tick=f;},innerWidth:1000,innerHeight:900};
    vm.runInNewContext(fs.readFileSync(__dirname+'/../ui.js','utf8').replace('/*DRW_LANG*/{}',()=>JSON.stringify(catalog)),{Ext,Proxmox,window});
    tick();
    const find=s=>handles.find(x=>x.type.endsWith(s));
    const button=text=>handles.find(x=>x.text===text);
    const reply=data=>requests.at(-1).success({result:{data:JSON.stringify(data)}});
    const inventory={old:leaf,node:'lab-01',pool:'rpool',state:'REMOVED',lang,tag:'tag',origin:{serial:old,via:'ZFS by-id'},
        choices:[{path:dest,tag:'key',text:'SSD',serial:target,wwn:'0x1234'}]};
    const plan={blocked:'',boot:'BIOS · GRUB',phrase:'ZFS rpool 98765',summary:'Plan',token,old:leaf,node:'lab-01',pool:'rpool',lang,
        source:old,target,dest,wwn:'0x1234',keep:[good]};
    const prepare=(override={})=>{
        btn.handler();
        reply(inventory);
        find('ComboBox').setValue(dest);
        button(t.preview).handler();
        reply({...plan,...override});
    };
    const field=id=>handles.find(x=>x.itemId==='drw'+id);
    const authorize=(a=old,b=target)=>{
        find('Checkbox').setValue(true);
        field('Source').setValue(a);
        field('Target').setValue(b);
        field('Phrase').setValue(plan.phrase);
    };
    const approve=(override={})=>reply({...plan,proof:'a'.repeat(48),...override});
    return {statusBtn,handles,approve,inventory,field,state,t,btn,rec,win,requests,alerts,find,button,reply,prepare,authorize};
}
test('membro ONLINE recusado',()=>{
    const s=setup();s.rec.state='ONLINE';s.btn.handler();assert.equal(s.requests.length,0);
});
test('recusa grupo e caminhos transitórios',()=>{
    const s=setup(); for(const n of ['mirror-0','/dev/sda','../dev','']){s.rec.name=n;s.btn.handler();}
    assert.equal(s.requests.length,0);
});
test('seleção alterada antes da execução',()=>{
    const s=setup();s.prepare();s.authorize();s.rec.name='ata-OTHER';s.button('Iniciar substituição').handler();
    assert.equal(s.requests.length,2);assert.equal(s.alerts.length,1);
});
test('inventário devolvido para outro nó',()=>{
    const s=setup();s.btn.handler();s.reply({node:'lab-02',pool:'rpool',old:leaf});assert.equal(s.alerts.length,1);
});
test('não existe pré-seleção automática',()=>{
    const s=setup();s.btn.handler();s.reply(s.inventory);
    s.button('Simular').handler();assert.equal(s.requests.length,1);
});
test('sem autorização não há submissão',()=>{
    const s=setup();s.prepare();const b=s.button('Iniciar substituição');assert.equal(b.disabled,true);
    b.handler();assert.equal(s.requests.length,2);
});
test('submissão única vinculada ao token e ao nó',()=>{
    const s=setup();s.prepare();s.authorize();const b=s.button('Iniciar substituição');
    assert.equal(b.disabled,false);b.handler();b.handler();assert.equal(s.requests.length,3);
    s.approve();s.state.confirm('yes');
    const [inv,plan,auth,apply]=s.requests;
    assert.equal(auth.params.op,'authorize');assert.equal(apply.params.proof,'a'.repeat(48));
    assert.equal(inv.params.leaf,leaf);assert.equal(plan.params.dest,dest);
    assert.equal(plan.params.choice,'key');assert.equal(apply.params.token,token);
    assert.equal(apply.params.dest,undefined);assert.equal(apply.url,'/nodes/lab-01/diskreplacewizard');
    assert.equal(apply.method,'POST');
    apply.success({result:{data:'UPID:123'}});
    assert.equal(s.find('TaskViewer').upid,'UPID:123');
});
test('não confunde um nó remoto com o nó da janela',()=>{
    const s=setup();s.win.url='/nodes/lab-02/disks/zfs/rpool';s.btn.handler();
    assert.equal(s.requests.length,0);
});
for (const lang of Object.keys(catalog)) {
    test('locale '+lang+' · toolbar, review, serials, API',()=>{
        const s=setup(lang,'en',lang);
        assert.equal(s.btn.text,s.t.replace+'…');
        s.prepare();
        const board=s.find('Component').html;
        for(const v of [old,target,good,s.t.source,s.t.target,s.t.erase]) assert.ok(board.includes(v));
        const b=s.button(s.t.execute);
        s.authorize(target,old);
        assert.equal(b.disabled,true);
        s.authorize();assert.equal(b.disabled,false);
        b.handler();
        s.approve();s.state.confirm('yes');
        const q=s.requests[3].params;
        assert.equal(q.lang,lang);assert.equal(q.source,old);assert.equal(q.target,target);assert.equal(q.ack,'1');
    });
}
for(const [cookie,def,lang] of [['pt-PT','de','pt'],['pt-br','de','pt_BR'],['__default__','nl','nl'],
    ['','de','de'],['zh-Hant','en','zh_TW'],['zh','en','zh_CN'],['uk-UA','en','ukr'],['fr_CA','en','fr'],
    ['constructor','en','en'],['unknown','en','en'],['el-GR','en','el_GR']]) {
    test('locale negotiation '+cookie,()=>{
        const s=setup(cookie,def,lang);
        assert.equal(s.btn.text,catalog[lang].replace+'…');
        s.prepare();assert.equal(s.requests[1].params.lang,lang);
    });
}
for (const [k,v] of Object.entries({source:good,target:old,keep:[target],wwn:'x',lang:'de',dest:'other',
    token:'abc',phrase:'ZFS wrongpool 33',pool:'wrong',node:'other',old:'different'})){
    test('plan mismatch '+k,()=>{
        const s=setup();s.prepare({[k]:v});
        assert.equal(s.alerts.length,1);assert.equal(s.button(s.t.execute).disabled,true);
    });
}
test('language changes on open dialog',()=>{
    const s=setup();s.prepare();s.authorize();s.state.cookie='nl';
    s.button(s.t.execute).handler();assert.equal(s.alerts.length,1);assert.equal(s.requests.length,2);
});
test('transport timeout cannot resubmit',()=>{
    const s=setup();s.prepare();s.authorize();const b=s.button(s.t.execute);
    b.handler();s.approve();s.state.confirm('yes');s.requests[3].failure({statusText:'Timeout'});s.authorize();b.handler();
    assert.deepEqual(s.requests.map(x=>x.params.op),['inventory','plan','authorize','apply','status']);assert.equal(b.disabled,true);
});
test('invalid API JSON',()=>{
    const s=setup();s.btn.handler();s.requests[0].success({result:{data:'not json'}});
    assert.equal(s.alerts.length,1);assert.equal(s.requests.length,1);
});
test('serial fields cannot be blank, partial, equal or from healthy disk',()=>{
    const s=setup();s.prepare();
    for(const pair of [['',target],[old,''],[old,old],[good,target],[old,target.slice(-5)],[old,target.toLowerCase()]]){
        s.authorize(...pair);s.button(s.t.execute).handler();
    }
    assert.equal(s.requests.length,2);
});
test('cancel separate approval',()=>{
  const s=setup();s.prepare();s.authorize();s.button(s.t.execute).handler();s.approve();
  s.state.confirm('no');assert.equal(s.requests.length,3);assert.equal(s.button(s.t.execute).disabled,false);
});
test('confirmation after changed selection refused',()=>{
  const s=setup();s.prepare();s.authorize();s.button(s.t.execute).handler();s.approve();
  s.rec.name='ata-OTHER';s.state.confirm('yes');assert.equal(s.requests.length,3);
});
test('bad authorization proof',()=>{
  const s=setup();s.prepare();s.authorize();s.button(s.t.execute).handler();s.approve({proof:'a'});
  assert.equal(s.requests.length,3);assert.equal(s.state.confirm,undefined);
});
test('status without selection',()=>{
  const s=setup();s.rec.name='rpool';s.rec.state='ONLINE';s.statusBtn.handler();
  assert.equal(s.requests[0].params.op,'status');
  s.reply({lang:'pt',node:'lab-01',pool:'rpool',status:'DEGRADED',ready:false});
  assert.equal(s.button(s.t.esp),undefined);assert.equal(s.find('Window').modal,true);
});
test('boot requires new identifiers and checkbox',()=>{
  const s=setup();s.statusBtn.handler();
  s.reply({lang:'pt',node:'lab-01',pool:'rpool',status:'ONLINE',action:'format',ready:true,pending:true,token,proof:'a'.repeat(48),
    target,source:old,keep:good,espNotice:'Sync\nESP CAFE-0101 · TEST',esp:dest+'-part2',boot:'UEFI · GRUB',phrase:'GRUB '+target});
  const go=s.button(s.t.esp);assert.equal(go.disabled,true);
  for(const [id,value] of [['bootSource',old],['bootTarget',target],['bootConfirm','GRUB '+target]])
    s.handles.find(x=>x.itemId===id).setValue(value);
  assert.equal(go.disabled,true);s.find('Checkbox').setValue(true);
  assert.equal(go.disabled,false);go.handler();go.handler();assert.equal(s.requests.length,2);
  assert.equal(s.requests[1].params.op,'boot');assert.equal(s.requests[1].params.target,target);
});
test('numeric GUID for unavailable leaf',()=>{
  const s=setup();s.rec.name='12345678901234567890';s.btn.handler();
  assert.equal(s.requests[0].params.leaf,s.rec.name);
});
test('WWN and GUID labels are not described as serial numbers',()=>{
  const s=setup();s.inventory.origin.kind='ZFS GUID';s.inventory.origin.serial='98765';
  const d=s.inventory.choices[0];d.kind='WWN';d.serial='0x5000000012345678';
  s.prepare({source:'98765',target:d.serial,sourceKind:'ZFS GUID',targetKind:'WWN'});
  assert.ok(s.field('Source').fieldLabel.includes('ZFS GUID'));
  assert.ok(s.field('Target').fieldLabel.includes('WWN'));
  s.authorize('98765',d.serial);assert.equal(s.button(s.t.execute).disabled,false);
});
test('read-only plan keeps details and cannot authorize',()=>{
    const s=setup();s.prepare({blocked:s.t.readonly});s.authorize();
    const go=s.button(s.t.execute);
    assert.ok(go.hidden && go.disabled);go.handler();
    assert.equal(s.requests.length,2);
    assert.ok(s.handles.some(x=>x.html?.includes(s.t.readonly)));
});
test('busy operation can be reviewed without a disk selection',()=>{
    const s=setup();s.statusBtn.handler();
    s.reply({lang:'pt',node:'lab-01',pool:'rpool',status:'',ready:false,pending:true,
        running:true,phase:'GPT_WRITING',elapsed:200,worker:'UPID:demo:'});
    const text=s.find('Window').items[0].value;
    for(const word of ['200 s','UPID:demo:','GPT_WRITING']) assert.ok(text.includes(word));
    assert.equal(s.button(s.t.esp),undefined);
});
for(const [action,phrase,label,part] of [['init','INIT GRUB '+target,'proxmox-boot-tool init',2],
    ['replace','ZFS rpool 98765',catalog.pt.replace,3]]){
    test('recovery requires confirmations for '+action,()=>{
        const s=setup();s.statusBtn.handler();
        s.reply({lang:'pt',node:'lab-01',pool:'rpool',status:'',ready:true,pending:true,
            token,proof:'a'.repeat(48),target,source:old,keep:good,espNotice:'Sync\nESP CAFE-0101 · TEST',esp:dest+'-part'+part,
            boot:'BIOS · GRUB',action,phrase});
        assert.equal(s.button(s.t.esp),undefined);
        const go=s.button(label);
        assert.equal(go.disabled,true);
        for(const [id,value] of [['bootSource',old],['bootTarget',target],['bootConfirm',phrase]])
            s.handles.find(x=>x.itemId===id).setValue(value);
        s.find('Checkbox').setValue(true);
        assert.equal(go.disabled,false);go.handler();go.handler();
        assert.equal(s.requests.length,2);assert.equal(s.requests[1].params.confirm,phrase);
    });
}
for(const flag of ['uncertain','running','readonly','blocked']){
    test('refuse contradictory recovery state '+flag,()=>{
        const s=setup();s.statusBtn.handler();
        s.reply({lang:'pt',node:'lab-01',pool:'rpool',status:'',ready:true,pending:true,
            token,proof:'a'.repeat(48),target,source:old,keep:good,espNotice:'Sync\nESP CAFE-0101 · TEST',esp:dest+'-part2',
            boot:'BIOS · GRUB',action:'format',phrase:'GRUB '+target,[flag]:true});
        assert.equal(s.button(s.t.esp),undefined);
    });
}
test('no late authorization after closing modal',()=>{
    const s=setup();s.prepare();s.authorize();s.button(s.t.execute).handler();
    s.find('Window').close();s.approve();
    assert.equal(s.state.confirm,undefined);assert.equal(s.requests.length,3);
});
test('old healthy member cannot be confirmed as source even during recovery',()=>{
    const s=setup();s.statusBtn.handler();
    s.reply({lang:'pt',node:'lab-01',pool:'rpool',status:'ONLINE',action:'format',ready:true,pending:true,
        token,proof:'a'.repeat(48),target,source:good,keep:good,espNotice:'Sync\nESP CAFE-0101 · TEST',esp:dest+'-part2',boot:'UEFI · GRUB',phrase:'GRUB '+target});
    assert.equal(s.button(s.t.esp),undefined);
});
test('stalled writer displays caution without a second submit',()=>{
    const s=setup();s.statusBtn.handler();
    s.reply({lang:'pt',node:'lab-01',pool:'rpool',status:'',action:'format',ready:true,pending:true,
        token,proof:'a'.repeat(48),target,source:old,keep:good,espNotice:'Sync\nESP CAFE-0101 · TEST',esp:dest+'-part2',boot:'UEFI · GRUB',
        phrase:'GRUB '+target,monitor:'STALLED',process:303,lastActivity:12345});
    const text=s.find('Window').items[0].value;
    for(const word of ['STALLED','PID 303',s.t.stalled,'I/O']) assert.ok(text.includes(word));
    assert.equal(s.button(s.t.esp),undefined);
});
test('all locales explicitly warn about undetected data before confirmation',()=>{
    for(const lang of Object.keys(catalog)){
        const s=setup(lang,'en',lang);s.prepare();
        assert.ok(s.t.unrecognized && s.find('Checkbox').boxLabel.includes(s.t.unrecognized));
        assert.ok(s.t.stalled && s.t.occupant);
    }
});

test('boot approval requires visible ESP scope',()=>{
  const s=setup();s.statusBtn.handler();
  s.reply({lang:'pt',node:'lab-01',pool:'rpool',status:'ONLINE',action:'format',ready:true,pending:true,token,proof:'a'.repeat(48),
    target,source:old,keep:good,esp:dest+'-part2',boot:'UEFI · GRUB',phrase:'GRUB '+target});
  assert.equal(s.button(s.t.esp),undefined);
});
test('worker, exit code and real scan observations are separate',()=>{
  const s=setup();s.statusBtn.handler();
  s.reply({lang:'pt',node:'lab-01',pool:'rpool',status:'scan: 18.5% done',workerState:'RUNNING',
    execution:'EXITED',exitCode:1,pending:true,ready:false});
  const text=s.find('Window').items[0].value;
  for(const part of ['18.5%','UPID · RUNNING','EXITED','exit 1']) assert.ok(text.includes(part));
  assert.equal(s.button(s.t.esp),undefined);
});
for(const invalid of [{execution:'UNKNOWN'},{execution:'STARTED'},{exitCode:1},{phase:'BOOT_INITIALIZING'}]){
    test('reject init despite inconsistent proof '+JSON.stringify(invalid),()=>{
        const s=setup();s.statusBtn.handler();
        s.reply({lang:'pt',node:'lab-01',pool:'rpool',status:'',ready:true,pending:true,
            token,proof:'a'.repeat(48),target,source:old,keep:good,espNotice:'Sync\nESP CAFE-0101 · TEST',esp:dest+'-part2',
            boot:'BIOS · GRUB',action:'init',phrase:'INIT GRUB '+target,...invalid});
        assert.equal(s.button('proxmox-boot-tool init'),undefined);
    });
}
for(const [field,value] of Object.entries({dest:dest+'2',source:good,target:old,wwn:'other',keep:[target],phrase:'ZFS rpool 22'})){
    test('late disk binding change '+field,()=>{
        const s=setup();s.prepare();s.authorize();s.button(s.t.execute).handler();
        s.approve({[field]:value});
        assert.equal(s.state.confirm,undefined);
        assert.equal(s.requests.length,3);
    });
}
for(const field of ['path','serial']){
    test('ambiguous inventory '+field,()=>{
        const s=setup();s.btn.handler();
        const d=s.inventory.choices[0];
        s.inventory.choices.push({...d,path:dest+'2',serial:target+'2',[field]:d[field]});
        s.reply(s.inventory);
        assert.equal(s.find('ComboBox'),undefined);
        assert.equal(s.alerts.length,1);
    });
}
for(const op of ['attest','recheck']){
    test('review cannot submit boot or format · '+op,()=>{
        const s=setup();s.statusBtn.handler();
        const proof='a'.repeat(48);
        const state=op==='attest'?{action:'attest',pending:false,phase:'BOOT_VERIFIED',independent:'PENDING',
            attestation:proof,phrase:'BOOT '+target}:{reviewOnly:true,pending:true,phase:'BOOT_INITIALIZING',
            execution:'EXITED',exitCode:1,reviewProof:proof,phrase:'CHECK '+target,blocked:'review',uncertain:true};
        s.reply({lang:'pt',node:'lab-01',pool:'rpool',status:'',ready:false,readonly:true,token,target,source:old,keep:good,...state});
        const go=s.button(op==='attest'?s.t.bootTest:s.t.refresh+' · ESP');
        assert.equal(go.disabled,true);
        for(const [id,value] of [['bootSource',old],['bootTarget',target],['bootConfirm',state.phrase]])
            s.handles.find(x=>x.itemId===id).setValue(value);
        s.find('Checkbox').setValue(true);
        assert.equal(go.disabled,false);go.handler();go.handler();
        assert.equal(s.requests.length,2);
        assert.equal(s.requests.at(-1).params.op,op);
        assert.equal(s.requests.at(-1).params.proof,proof);
    });
}
for (const op of ['close','renew']) {
    test(op+' uses a dedicated receipt and never posts a disk write',()=>{
        const s=setup();s.statusBtn.handler();
        const proof='d'.repeat(48);
        const phase=op==='renew'?'BOOT_VERIFIED':'GPT_WRITING';
        const phrase=op.toUpperCase()+' '+target;
        s.reply({lang:'pt',node:'lab-01',pool:'rpool',status:'',ready:false,readonly:true,token,target,source:old,
            adminAction:op,pending:op==='close',phase,adminProof:proof,phrase,keep:good});
        const go=s.button(op==='close'?s.t.close+' · '+s.t.check:s.t.refresh+' · '+s.t.bootTest);
        assert.equal(go.disabled,true);
        for(const [id,value] of [['bootSource',old],['bootTarget',target],['bootConfirm',phrase]])
            s.handles.find(x=>x.itemId===id).setValue(value);
        s.find('Checkbox').setValue(true);
        assert.equal(go.disabled,false);go.handler();go.handler();
        assert.deepEqual(s.requests.map(x=>x.params.op),['status',op]);
        assert.equal(s.requests.at(-1).params.proof,proof);
    });
}
