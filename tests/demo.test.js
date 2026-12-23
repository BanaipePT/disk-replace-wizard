'use strict';
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),test=require('node:test');
const langs=require('../locales.json');
const html=fs.readFileSync(__dirname+'/../demo.html','utf8');
const code=html.split('<script>')[1].split('</script>')[0];
const ui=fs.readFileSync(__dirname+'/../ui.js','utf8');
test('offline demo uses the production serial cards and catalog',()=>{
    assert.ok(html.includes('connect-src \'none\''));
    assert.ok(code.includes(ui.slice(ui.indexOf('    function cards('),ui.indexOf('    function details('))));
    assert.ok(code.includes(JSON.stringify(langs,null,2)));
});
function page(){
    const el={};
    for (const [,id] of html.matchAll(/\bid="([^"]+)"/g)) {
        el[id]={dataset:{},add(v){this.options.push(v);},options:[],showModal(){assert.ok(!this.open);this.open=true;},close(){this.open=false;}};
    }
    for (const id of ['theme','scenario']) el[id].options=[{},{}];
    el.firmware.value='BIOS · GRUB';
    const document={documentElement:{dataset:{}},getElementById:id=>el[id]};
    function Option(text,value){this.text=text;this.value=value;}
    vm.runInNewContext(code,{document,Option,Intl});
    el.doc=document;
    return el;
}
function fill(e,a,b){
    e.a.value=a;e.b.value=b;e.c.value=e.challenge.textContent;
    e.ack.checked=true;e.ack.onchange();
}
test('demo · locked, swapped, verified and cleared on locale switch',()=>{
    const e=page();
    for(const k of Object.keys(langs)){
        e.language.value=k;e.language.onchange();
        assert.ok(e.title.textContent.startsWith(langs[k].replace));
        assert.equal(e.run.disabled,true);
        assert.equal(e.a.value,'');
        assert.equal(e.ack.checked,false);
        e.dest.value='0';e.dest.onchange();e.run.onclick();
        fill(e,'DEMONEW0003','DEMOOLD0001');assert.equal(e.run.disabled,true);
        fill(e,'DEMOOLD0001','DEMONEW0003');assert.equal(e.run.disabled,false);
        e.run.onclick(); assert.equal(e.final.open,true);
        e.back.onclick();assert.equal(e.final.open,false);
    }
});
test('modal open, close, reopen + theme',()=>{
    const e=page();assert.ok(e.wizard.open);e.x.onclick();assert.ok(!e.wizard.open);
    e.open.onclick();assert.ok(e.wizard.open);
    e.theme.value='light';e.theme.onchange();assert.equal(e.doc.documentElement.dataset.theme,'light');
});
test('click source and target opens actual modal details',()=>{
    const e=page();
    const click=drw=>e.board.onclick({target:{closest:()=>({dataset:{drw}})}});
    click('source');assert.ok(e.details.open);assert.ok(e.info.innerHTML.includes('REMOVED'));e.xx.onclick();
    e.dest.value='3';e.dest.onchange();click('target');assert.ok(e.details.open);
    assert.ok(e.info.innerHTML.includes('480 GiB'));e.closeDetails.onclick();assert.ok(e.wizard.open);
});
for (const [index,target] of [['0','DEMONEW0003'],['1','0x5000dddd00000002'],['2','pci-0000:03:00.0-ata-4']]){
    test('demo end-to-end '+index,()=>{
        const e=page();e.scenario.selectedIndex=1;e.firmware.value='UEFI · systemd-boot';e.scenario.onchange();
        e.dest.value=index;e.dest.onchange();e.run.onclick();
        fill(e,'98765',target);assert.ok(!e.run.disabled);
        e.run.onclick();e.accept.onclick();e.run.onclick();
        assert.equal(e.challenge.textContent,'systemd-boot '+target);
        fill(e,'98765',target);e.run.onclick();e.accept.onclick();assert.ok(e.notice.textContent.includes('ESP OK'));
    });
}
test('UFS target remains inspectable but cannot be erased',()=>{
    const e=page();e.dest.value='3';e.dest.onchange();e.run.onclick();
    assert.ok(e.notice.textContent.includes(langs.pt.protected));
    fill(e,'DEMOOLD0001','DEMOUSED004');assert.ok(e.run.disabled);
    e.run.onclick();assert.ok(!e.final.open);
});
