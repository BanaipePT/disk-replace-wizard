;(() => {
    'use strict';
    if (window.diskReplaceWizardInstalled) return;
    window.diskReplaceWizardInstalled = true;
    const catalog=/*DRW_LANG*/{};
    function locale(value) {
        const val=String(value||'').trim().toLowerCase().replaceAll('-','_').split('.')[0];
        if (['zh_hant','zh_hant_tw','zh_hk'].includes(val)) return 'zh_TW';
        const base=val.split('_')[0];
        const alias={uk:'ukr',el:'el_GR',zh:'zh_CN',no:'nb',iw:'he'};
        return Object.keys(catalog).find(k=>k.toLowerCase()===val) ||
            (Object.hasOwn(catalog,base) ? base : Object.hasOwn(alias,base) ? alias[base] : 'en');
    }
    function active() {
        const cookie=Ext.util?.Cookies?.get?.('PVELangCookie');
        return locale((cookie && cookie!=='__default__' ? cookie : null) ||
            Proxmox.defaultLang || window.document?.documentElement?.lang || 'en');
    }
    const escape = s => Ext.String.htmlEncode(String(s));
    const validName = s => typeof s === 'string' && /^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}$/.test(s);
    function context(win, record, poolOnly=false) {
        const name = record?.get('name') || record?.get('text');
        const state = record?.get('state') || record?.get('health') || record?.get('status');
        let leaf;
        if(!poolOnly) {
            if (typeof name!=='string' || (state && !['OFFLINE','REMOVED','FAULTED','UNAVAIL'].includes(state))) return;
            leaf=name.startsWith('/dev/disk/') || /^[1-9][0-9]{0,19}$/.test(name) ? name : '/dev/disk/by-id/'+name;
            if (!/^(?:[1-9][0-9]{0,19}|\/dev\/disk\/by-(?:id|path)\/[a-zA-Z0-9_.:+-]+)$/.test(leaf) ||
                /^\/dev\/disk\/by-id\/(?!ata-|wwn-|nvme-|virtio-|scsi-)/.test(leaf)) return;
        }
        const urls = [win.url,win.baseurl,win.baseUrl,win.apiCall,win.apiurl].filter(x=>typeof x==='string');
        const url = urls.join(' ').match(/\/nodes\/([\w.-]+)\/disks\/zfs(?:\/([\w.-]+))?/);
        const root = record?.getOwnerTree?.()?.getRootNode?.()?.firstChild?.get('name');
        const node = win.nodename || win.node || url?.[1];
        const pool = win.zpool || win.pool || win.poolname || win.zpoolname || url?.[2] || (validName(win.name) ? win.name : undefined) ||
            (validName(root) && !/^(mirror|raidz\d)-\d+$/.test(root) ? root : undefined);
        if (!validName(node) || !validName(pool) || node==='localhost') return;
        if ((url?.[1] && url[1]!==node) || (url?.[2] && url[2]!==pool)) return;
        return {node,pool,leaf};
    }
    function idLabel(t,k) {
        return !k || k==='serial' ? t.serial : k;
    }
    function cards(lang,source,mode,target,wwn,keep,sk='serial',tk='serial',boot=false) {
        const t=catalog[lang];
        const item=(role,sn,detail,kind,action,icon)=>{
            const title=escape(role)+' · '+escape(idLabel(t,kind));
            return '<button type="button" data-drw="'+action+'" '+(sn?'':'disabled')+
                ' style="background:transparent;color:inherit;border:1px solid rgba(135,135,135,.54);'+
                'border-radius:2px;text-align:start;padding:9px 11px;flex:1 1 232px;min-width:0;font:inherit;cursor:'+(sn?'pointer':'default')+'">'+
                '<span style="display:block;font:inherit;line-height:1.55"><i aria-hidden="true" class="fa '+icon+'"></i> '+title+
                (sn?' <span style="float:right;font-size:15px" aria-hidden="true">ⓘ</span>':'')+'</span>'+
                '<bdi dir="ltr" style="display:block;overflow-wrap:anywhere;white-space:normal;font:bold 20px/1.6 monospace">'+escape(sn||'—')+'</bdi>'+
                '<bdi dir="ltr" style="font:12px/1.4 monospace;overflow-wrap:anywhere">'+escape(detail||'')+'</bdi></button>';
        };
        return '<div dir="'+(['ar','fa','he'].includes(lang)?'rtl':'ltr')+'"><div style="display:flex;flex-wrap:wrap;gap:8px">'+
            item(t.source,source,mode,sk,'source','fa-hdd-o')+
            item(boot?'ESP':t.target,target,wwn?'WWN '+wwn:'',tk,'target','fa-hdd-o')+'</div>'+
            (keep?.length?'<div style="margin-top:9px;line-height:1.5">✓ '+escape(t.keep)+
                ' &nbsp; <bdi dir="ltr" style="font:bold 14px monospace;overflow-wrap:anywhere">'+escape(keep.join(' · '))+'</bdi></div>':'')+
            '<div style="margin-top:8px;line-height:1.45"><span style="color:#e5a000">⚠</span> '+escape(boot?t.boot:t.erase)+'</div></div>';
    }
    function details(t,role,rows) {
        if(!rows?.length) return;
        const html=rows.map(([k,v])=>'<tr><td style="padding:6px 12px;border-bottom:1px solid #8885">'+escape(k)+'</td>'+
            '<td dir="ltr" style="font-family:monospace;white-space:normal;overflow-wrap:anywhere;border-bottom:1px solid #8885;padding:6px;user-select:text">'+escape(v)+'</td></tr>').join('');
        const modal=Ext.create('Ext.window.Window',{title:role+' · ZFS',modal:true,constrain:true,
            width:Math.min(690,window.innerWidth-35),maxHeight:window.innerHeight-64,scrollable:true,
            html:'<table style="width:100%;table-layout:fixed;border-collapse:collapse;font:inherit;color:inherit"><colgroup><col style="width:28%"><col></colgroup>'+html+'</table>',
            buttons:[{text:t.close,handler:()=>modal.close()}]});
        modal.show();
    }
    function bindBoard(c,getRows,t) {
        c.on('afterrender',()=>c.getEl().on('click',(_event,b)=>{
            const side=b.getAttribute('data-drw');
            if(side==='source'||side==='target') details(t,t[side],getRows(side));
        },null,{delegate:'button[data-drw]'}));
    }
    function wizard(win,tree,poolOnly=false) {
        const lang=active(),t=catalog[lang];
        const selected=()=>context(win,tree.getSelectionModel().getSelection()[0],poolOnly);
        const original=selected();
        const warn=msg=>Ext.Msg.alert('Disk Replace Wizard',escape(msg));
        if (!original) return warn(t.pick+' · REMOVED / FAULTED / UNAVAIL / OFFLINE · by-id');
        const {node,pool,leaf}=original;
        let dialog,result,pending=false,sent=false;
        const current=()=>!win.destroyed && active()===lang && JSON.stringify(selected())===JSON.stringify(original);
        function request(op,params,cb) {
            if (pending) return;
            if (!current()) return warn(t.changed);
            pending=true;
            dialog?.setLoading(true);
            const reset=()=>{
                pending=false;
                if (dialog && !dialog.destroyed) dialog.setLoading(false);
            };
            const failed=r=>{
                reset();
                if (sent && dialog && !dialog.destroyed) {
                    dialog.close();
                    if (!win.destroyed) wizard(win,tree,true);
                }
                if (op==='plan' && dialog && !dialog.destroyed) dialog.close();
                warn(t.error+' · '+(r?.result?.message || r?.statusText || 'API')+' · '+t.check);
            };
            try {
                Proxmox.Utils.API2Request({
                    url:'/nodes/'+node+'/diskreplacewizard',method:'POST',params:{op,lang,...params},
                    failure:failed,
                    success:r=>{
                        reset();
                        if (!['apply','boot','attest','recheck','renew','close'].includes(op) && (dialog?.destroyed || !current())) return warn(t.changed);
                        try {
                            const data=r.result.data;
                            if (['apply','boot','attest','recheck','renew','close'].includes(op)) {
                                if (typeof data!=='string' || !data.startsWith('UPID:')) return failed();
                                return cb(data);
                            }
                            const obj=JSON.parse(data);
                            if (obj.lang!==lang || obj.node!==node || obj.pool!==pool || (!poolOnly && obj.old!==leaf))
                                return warn(t.changed);
                            cb(obj);
                        } catch { failed(); }
                    },
                });
            } catch { failed(); }
        }
        if (poolOnly) {
            const show=()=>request('status',{pool},r=>{
                const init=r.action==='init', replace=r.action==='replace';
                const attest=r.action==='attest' && r.phase==='BOOT_VERIFIED' && r.independent==='PENDING' &&
                    r.pending===false && r.phrase==='BOOT '+r.target;
                const recheck=r.reviewOnly===true && r.phase==='BOOT_INITIALIZING' && r.pending===true &&
                    r.execution==='EXITED' && Number.isInteger(r.exitCode) && r.exitCode!==0 && r.phrase==='CHECK '+r.target;
                const admin=(r.adminAction==='close' && r.pending===true || r.adminAction==='renew' && r.phase==='BOOT_VERIFIED' && r.pending===false) &&
                    r.phrase===r.adminAction.toUpperCase()+' '+r.target && !r.proof && !r.reviewProof && !r.attestation;
                const title=admin?(r.adminAction==='close'?t.close+' · '+t.check:t.refresh+' · '+t.bootTest):attest?t.bootTest:recheck?t.refresh+' · ESP':replace?t.replace:init?'proxmox-boot-tool init':t.esp;
                const loader=(init?'INIT ':'')+(r.boot?.includes('systemd-boot')?'systemd-boot ':'GRUB ');
                const validAction=replace ? /^ZFS [a-zA-Z0-9._-]+ [1-9][0-9]{0,19}$/.test(r.phrase) &&
                    r.phrase.split(' ')[1]===pool && r.esp?.endsWith('-part3') :
                    (init || r.action==='format') && r.phrase===loader+r.target && r.esp?.endsWith('-part2');
                const scope=typeof r.espNotice==='string' && /\nESP [A-F0-9]{4}-[A-F0-9]{4} · /.test(r.espNotice);
                const recoverable=!['UNKNOWN','STARTED'].includes(r.execution) &&
                    (r.exitCode==null || r.exitCode===0) && r.phase!=='BOOT_INITIALIZING';
                const ready=recoverable && validAction && (replace || scope) && !r.monitor && r.keep && r.keep!==r.source && r.keep!==r.target && !r.readonly && !r.uncertain && !r.running && !r.blocked &&
                    r.ready===true && r.pending===true && /^[a-f0-9]{48}$/.test(r.proof) &&
                    /^[a-f0-9]{32}$/.test(r.token) && r.target && r.source && r.source!==r.target;
                const proof=admin?r.adminProof:attest?r.attestation:recheck?r.reviewProof:r.proof;
                const review=(admin||attest||recheck) && !r.running && !r.monitor && r.ready===false &&
                    r.source && r.target && r.keep && r.keep!==r.source && r.keep!==r.target && r.source!==r.target &&
                    /^[a-f0-9]{48}$/.test(proof) && /^[a-f0-9]{32}$/.test(r.token);
                const stamp=value=>Number.isFinite(value)?new Date(value*1000).toLocaleString():'';
                const state=[r.monitor,r.monitor==='STALLED'?t.stalled:'',
                    r.process?'PID '+r.process:'',r.sampledAt?t.refresh+' · '+stamp(r.sampledAt):'',
                    r.monitor?(r.ioScope==='PID'?'PID I/O · ':'I/O · ')+(stamp(r.lastActivity)||t.unknown):'',r.observedAt?t.refresh+' · '+stamp(r.observedAt):'',r.readonly?t.readonly:'',r.operationPool,r.historical?'↶ '+r.phase:r.phase,stamp(r.lastChange),r.operation,
                    Number.isFinite(r.elapsed)?r.elapsed+' s':'',r.worker,r.workerState?'UPID · '+r.workerState:'',r.execution,Number.isInteger(r.exitCode)?'exit '+r.exitCode:'',
                    r.running&&!r.zfs?'ZFS % · '+t.unknown:'',r.uncertain?t.check:'',r.blocked].filter(Boolean);
                const items=[{xtype:'textareafield',readOnly:true,height:208,value:[...state,...(r.protected||[]),r.historical?'↓ '+t.status:'',r.status].join('\n'),
                    fieldStyle:'font:12px/1.5 monospace;direction:ltr;'}];
                if(r.independent) {
                    const checks=(r.verified||[]).map(id=>'✓ ESP '+escape(id)+' · kernel / initrd').join('<br>');
                    items.push({xtype:'component',html:checks+'<br><b>'+escape(t.bootTest)+'</b> · '+escape(r.independent)});
                }
                if((r.pending||review) && r.source && r.target){
                    const board=Ext.create('Ext.Component',{html:cards(lang,r.source,'ZFS',r.target,null,r.protected||[r.keep],r.sourceKind,r.targetKind,!replace)});
                    bindBoard(board,side=>r[side+'Info'],t);
                    items.push(board,{xtype:'component',html:'<b>'+escape(r.boot)+'</b> · <bdi style="overflow-wrap:anywhere">'+escape(r.esp)+'</bdi>'});
                    if(scope) items.push({xtype:'component',html:'<div style="white-space:pre-wrap;overflow-wrap:anywhere">'+escape(r.espNotice)+'</div>'});
                    if(!ready && !r.blocked) items.push({xtype:'component',html:escape(t.busy)});
                }
                const buttons=[{text:t.close,handler:()=>dialog.close()},'->',
                    {text:t.refresh,handler:()=>{if(!pending&&!sent){dialog.close();dialog=undefined;show();}}}];
                if(ready || review){
                    const field=(title,value,id)=>Ext.create('Ext.form.field.Text',{fieldLabel:escape(title)+' · <bdi style="overflow-wrap:anywhere">'+escape(value)+'</bdi>',
                        labelAlign:'top',itemId:id,maxLength:245,emptyText:t.type,fieldStyle:'font:15px monospace;direction:ltr;',
                        inputAttrTpl:'autocomplete="off" spellcheck="false" autocapitalize="off"'});
                    const a=field(t.source+' · '+idLabel(t,r.sourceKind),r.source,'bootSource');
                    const b=field((attest||admin?t.serial:replace?t.target:'ESP')+' · '+idLabel(t,r.targetKind),r.target,'bootTarget');
                    const c=field(t.type+' · 120 s',r.phrase,'bootConfirm');
                    const ack=Ext.create('Ext.form.field.Checkbox',{boxLabel:admin?escape(title+' · '+t.readonly):attest?escape(t.bootAck):recheck?escape(title+' · '+t.check):replace?t.ack:title+' · '+t.boot});
                    items.push(a,b,c,ack);
                    const valid=()=>!sent && !pending && a.getValue()===r.source && b.getValue()===r.target &&
                        c.getValue()===r.phrase && ack.getValue()===true;
                    const go=Ext.create('Ext.button.Button',{text:title,disabled:true,handler:()=>{
                        if(!valid() || !current()) return warn(t.changed);
                        sent=true;go.setDisabled(true);
                        request(admin?r.adminAction:attest?'attest':recheck?'recheck':'boot',{pool,token:r.token,proof,source:a.getValue(),target:b.getValue(),
                            ack:'1',confirm:c.getValue()},upid=>{
                            if(!dialog.destroyed) dialog.close();
                            Ext.create('Proxmox.window.TaskViewer',{upid}).show();
                        });
                    }});
                    for(const f of [a,b,c,ack]) f.on('change',()=>go.setDisabled(!valid()));
                    buttons.push(go);
                }
                dialog=Ext.create('Ext.window.Window',{title:t.status+' · '+escape(node)+' / '+escape(pool),modal:true,constrain:true,
                    width:Math.min(800,window.innerWidth-30),maxHeight:window.innerHeight-32,bodyPadding:12,scrollable:true,
                    layout:'anchor',defaults:{anchor:'100%',margin:'0 0 8 0'},items,buttons});
                dialog.show();
            });
            show();
            return;
        }
        request('inventory',{pool,leaf},inv=>{
            const serial=s=>typeof s==='string' && /^[A-Za-z0-9_.:+-]{3,220}$/.test(s);
            if (!serial(inv.origin?.serial)) return warn(t.invalid+' · '+t.source);
            if (!Array.isArray(inv.choices) || new Set(inv.choices.map(d=>d.path)).size!==inv.choices.length ||
                new Set(inv.choices.map(d=>d.serial?.toLowerCase())).size!==inv.choices.length)
                return warn(t.changed);
            if (!inv.choices.length) return warn(t.empty);
            const board=Ext.create('Ext.Component',{html:cards(lang,inv.origin.serial,inv.origin.via,null,null,null,inv.origin.kind)});
            const select=Ext.create('Ext.form.field.ComboBox',{
                fieldLabel:t.target,labelAlign:'top',queryMode:'local',editable:false,
                forceSelection:true,displayField:'text',valueField:'path',
                store:Ext.create('Ext.data.Store',{fields:['path','text','tag','serial','wwn'],data:inv.choices}),
                listConfig:{getInnerTpl:()=>'{text:htmlEncode}'},
            });
            const chosen=()=>inv.choices.find(x=>x.path===select.getValue());
            bindBoard(board,side=>side==='source'?inv.details:chosen()?.details,t);
            select.on('change',()=>{
                if (result) return;
                const d=chosen();
                board.update(cards(lang,inv.origin.serial,inv.origin.via,d?.serial,d?.wwn,null,inv.origin.kind,d?.kind));
            });
            const info=Ext.create('Ext.form.field.TextArea',{
                readOnly:true,height:130,hidden:true,fieldStyle:'font-family:monospace;font-size:12px;line-height:1.45;',
            });
            const mode=Ext.create('Ext.Component',{hidden:true});
            const field=(role,key)=>Ext.create('Ext.form.field.Text',{hidden:true,labelAlign:'top',itemId:key,
                fieldLabel:role,emptyText:t.type,maxLength:245,fieldStyle:'font: bold 16px monospace; direction:ltr;',
                inputAttrTpl:'autocomplete="off" spellcheck="false" autocapitalize="off" autocorrect="off"'});
            const from=field(t.source+' · '+t.serial,'drwSource'),to=field(t.target+' · '+t.serial,'drwTarget');
            const phrase=field(t.type,'drwPhrase');
            const ack=Ext.create('Ext.form.field.Checkbox',{hidden:true,boxLabel:t.unrecognized+' '+t.ack});
            const sim=Ext.create('Ext.button.Button',{text:t.preview,handler:()=>{
                const d=chosen();
                if (!d || !serial(d.serial) || d.serial===inv.origin.serial) return warn(t.pick+' · '+t.target);
                select.setDisabled(true);
                request('plan',{pool,leaf,dest:d.path,tag:inv.tag,choice:d.tag},res=>{
                    if (res.dest!==d.path || res.source!==inv.origin.serial || res.target!==d.serial ||
                        res.wwn!==d.wwn || res.sourceKind!==inv.origin.kind || res.targetKind!==d.kind || !res.boot || !/^[0-9a-f]{32}$/.test(res.token) ||
                        !Array.isArray(res.keep) || !res.keep.length || res.keep.some(s=>!serial(s)||[res.target.toLowerCase(),res.source.toLowerCase()].includes(s.toLowerCase())) ||
                        new Set(res.keep.map(s=>s.toLowerCase())).size!==res.keep.length ||
                        res.keep.includes(res.source) || chosen()?.path!==res.dest ||
                        !/^ZFS [a-zA-Z0-9._-]+ [0-9]{1,20}$/.test(res.phrase) || res.phrase.split(' ')[1]!==pool)
                        return warn(t.changed);
                    result=res;
                    board.update(cards(lang,res.source,inv.origin.via,res.target,res.wwn,res.keep,res.sourceKind,res.targetKind));
                    sim.hide();select.hide();
                    info.setValue(res.summary);
                    if(res.blocked){
                        mode.update('<b>'+escape(res.blocked)+'</b>');
                        info.show();mode.show();dialog.center?.();
                        return;
                    }
                    mode.update('<b>'+escape(res.boot)+'</b> &nbsp; · &nbsp; 10 min');
                    from.setFieldLabel(t.source+' · '+escape(idLabel(t,res.sourceKind))+' &nbsp; <bdi dir="ltr" style="font:bold 17px monospace;overflow-wrap:anywhere">'+escape(res.source)+'</bdi>');
                    to.setFieldLabel(t.target+' · '+escape(idLabel(t,res.targetKind))+' &nbsp; <bdi dir="ltr" style="font:bold 17px monospace;overflow-wrap:anywhere">'+escape(res.target)+'</bdi>');
                    phrase.setFieldLabel(t.type+' · '+escape(res.phrase));
                    [info,mode,from,to,phrase,ack,apply].forEach(x=>x.show());dialog.center?.();
                });
            }});
            const valid=()=>!sent && result && result.blocked==='' && chosen()?.path===result.dest && ack.getValue()===true &&
                from.getValue()===result.source && to.getValue()===result.target && phrase.getValue()===result.phrase;
            const apply=Ext.create('Ext.button.Button',{text:t.execute,hidden:true,disabled:true,handler:()=>{
                if (!valid()) return;
                if (!current()) return warn(t.changed);
                if(pending) return;
                const params={pool,token:result.token,confirm:phrase.getValue(),source:from.getValue(),target:to.getValue(),ack:'1'};
                apply.setDisabled(true);
                request('authorize',params,r=>{
                    if(!valid() || r.token!==result.token || r.source!==result.source || r.target!==result.target ||
                       r.dest!==result.dest || r.boot!==result.boot || r.phrase!==result.phrase ||
                       r.wwn!==result.wwn || JSON.stringify(r.keep)!==JSON.stringify(result.keep) || !/^[a-f0-9]{48}$/.test(r.proof)) return warn(t.changed);
                    const html='<b>'+escape(node)+' / '+escape(pool)+' · '+escape(r.boot)+'</b><br><br>'+
                        escape(t.source)+' &nbsp; <bdi style="font:bold 17px monospace;overflow-wrap:anywhere">'+escape(r.source)+'</bdi><br>'+
                        escape(t.target)+' · '+escape(r.dest)+' &nbsp; <bdi style="font:bold 17px monospace;overflow-wrap:anywhere">'+escape(r.target)+'</bdi><br><br>'+
                        escape(t.unrecognized)+'<br>'+escape(t.erase)+'<br>'+escape(t.arm)+' · 120 s';
                    Ext.Msg.confirm(t.arm+' · '+t.replace,html,answer=>{
                        if(answer!=='yes'){apply.setDisabled(!valid());return;}
                        if(!current()||!valid()||dialog.destroyed) return warn(t.changed);
                        sent=true;
                        apply.setDisabled(true);
                        request('apply',{...params,proof:r.proof},upid=>{
                            if (!dialog.destroyed) dialog.close();
                            const view=Ext.create('Proxmox.window.TaskViewer',{upid});
                            view.on('destroy',()=>{if(!win.destroyed) wizard(win,tree,true);});
                            view.show();
                        });
                    });
                });
            }});
            for(const f of [ack,from,to,phrase]) f.on('change',()=>apply.setDisabled(!valid()));
            dialog=Ext.create('Ext.window.Window',{
                title:t.replace+' · '+escape(node)+' / '+escape(pool),modal:true,
                width:Math.min(850,window.innerWidth-35),maxHeight:window.innerHeight-30,
                bodyPadding:14,scrollable:true,layout:'anchor',defaults:{anchor:'100%',margin:'0 0 8 0'},
                items:[{xtype:'component',html:'<b>'+escape(inv.state)+'</b> &nbsp; <bdi dir="ltr" style="overflow-wrap:anywhere">'+escape(leaf)+'</bdi>'},
                       board,select,mode,info,from,to,phrase,ack],
                buttons:[{text:t.close,handler:()=>dialog.close()},'->',sim,apply],
            });
            dialog.show();
        });
    }
    function attach() {
        if (!window.Ext || !Ext.ComponentQuery || !window.Proxmox?.Utils?.API2Request) return;
        for (const w of Ext.ComponentQuery.query('window')) {
            if (!/\.ZFSDetail$/i.test(w.$className || '') || w.destroyed) continue;
            const lang=active(),t=catalog[lang];
            if (w.drwAttached) {
                if(w.drwAttached.lang!==lang){
                    w.drwAttached.button?.setText(t.replace+'…');
                    w.drwAttached.status?.setText(t.status);
                    w.drwAttached.lang=lang;
                }
                continue;
            }
            const tree=w.down('treepanel');
            if (!tree) continue;
            w.drwAttached={lang};
            tree.addDocked({xtype:'toolbar',dock:'top',items:[
                {text:t.replace+'…',iconCls:'fa fa-exchange',handler:()=>wizard(w,tree),
                 listeners:{afterrender:b=>{w.drwAttached.button=b;}}},
                {text:t.status,iconCls:'fa fa-tasks',handler:()=>wizard(w,tree,true),
                 listeners:{afterrender:b=>{w.drwAttached.status=b;}}},
            ]});
        }
    }
    window.setInterval(attach,1200);
})();
