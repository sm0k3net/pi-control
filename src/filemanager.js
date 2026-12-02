'use strict';
const fm={left:{kind:'remote',root:'home',path:'',selected:null,selection:new Set(),items:[]},right:{kind:'remote',root:'home',path:'',selected:null,selection:new Set(),items:[],handle:null,stack:[]},active:'left',loaded:false,editor:null};
const fmEl=id=>document.getElementById(id);const fmMsg=m=>{fmEl('fm-message').textContent=m};
function fmSize(n){if(n<1024)return n+' Б';if(n<1048576)return (n/1024).toFixed(1)+' КиБ';if(n<1073741824)return (n/1048576).toFixed(1)+' МиБ';return (n/1073741824).toFixed(2)+' ГиБ'}
function fmPath(p,name){return p?p+'/'+name:name}
function fmCurrent(){return fm[fm.active]}
function fmOther(){return fm[fm.active==='left'?'right':'left']}
function fmEntries(pane=fmCurrent()){return pane.items.filter(item=>pane.selection.has(item.name))}
function fmUsable(item){return !item.symlink&&(!item.mode||/^[-d]/.test(item.mode))}
function fmVisible(side){
 const pane=fm[side],query=fmEl('fm-filter-'+side).value.toLowerCase(),sort=fmEl('fm-sort-'+side).value;
 return pane.items.filter(item=>item.name.toLowerCase().includes(query)).sort((a,b)=>
  Number(b.directory)-Number(a.directory)||(sort==='size'?(b.size||0)-(a.size||0):
   sort==='date'?(b.modified||0)-(a.modified||0):a.name.localeCompare(b.name)));
}
function fmSelect(side,item,{toggle=false,range=false,keep=false,focus=false}={}){
 const pane=fm[side];
 fm.active=side;
 if(range&&pane.anchor){
  const ordered=fmVisible(side);
  const from=ordered.findIndex(x=>x.name===pane.anchor),to=ordered.indexOf(item);
  if(from>=0&&to>=0){
   if(!toggle)pane.selection.clear();
   for(const entry of ordered.slice(Math.min(from,to),Math.max(from,to)+1))pane.selection.add(entry.name);
  }else pane.selection=new Set([item.name]);
 }else if(toggle){
  if(pane.selection.has(item.name))pane.selection.delete(item.name);else pane.selection.add(item.name);
  pane.anchor=item.name;
 }else if(!keep||!pane.selection.has(item.name)){
  pane.selection=new Set(item?[item.name]:[]);
  pane.anchor=item?.name;
 }
 fmRender('left');fmRender('right');fmToolbar();
 if(focus&&item)fmEl('fm-list-'+side).querySelector('[data-file-name="'+CSS.escape(item.name)+'"]')?.focus();
}
function fmDestination(pane,side){
 if(pane.kind==='local')return pane.stack.at(-1)?.name||'папку устройства';
 return fmEl('fm-root-'+side).selectedOptions[0]?.textContent+
  (pane.path?' / '+pane.path:'');
}
const fmArchive=/\.(zip|tar\.gz|tgz|tar)$/i;
function fmActions(){
 const pane=fmCurrent(),dest=fmOther(),items=fmEntries(),selected=items.length>0;
 const valid=selected&&items.every(fmUsable),single=valid&&items.length===1,remote=pane.kind==='remote';
 const files=valid&&items.every(x=>!x.directory);
 const otherFolder=pane.root!==dest.root||pane.path!==dest.path;
 const twoRemote=remote&&dest.kind==='remote'&&otherFolder;
 const toBrowser=remote&&dest.kind==='local'&&dest.handle&&files;
 const fromBrowser=pane.kind==='local'&&dest.kind==='remote'&&files;
 return {'fm-mkdir':remote,'fm-newfile':remote,'fm-copy':valid&&(twoRemote||toBrowser||fromBrowser),
  'fm-move':valid&&twoRemote,'fm-delete':valid&&remote,'fm-rename':single&&remote,
  'fm-chmod':valid&&remote,'fm-archive':valid&&remote&&items.length<=200,
  'fm-extract':remote&&files&&items.every(x=>fmArchive.test(x.name)),
  'fm-download':files,'fm-preview':remote&&single&&!items[0].directory&&/\.(png|jpe?g|gif|webp)$/i.test(items[0].name),
  'fm-edit':remote&&single&&!items[0].directory&&items[0].size<=1048576,
  'fm-telegram':remote&&single&&files,'fm-share':remote&&single};
}
function fmToolbar(){
 const entries=fmEntries();
 fmCurrent().selected=entries.length===1?entries[0]:null;
 const label=entries.length===1?entries[0].name:entries.length?'Выбрано: '+entries.length:'Ничего не выбрано';
 fmEl('fm-selected').textContent=label;
 const destination=fmDestination(fmOther(),fm.active==='left'?'right':'left');
 const arrow=fm.active==='left'?' →':' ←';
 const english=document.documentElement.lang==='en';
 for(const [id,caption] of [['fm-copy',english?'Copy':'Копировать'],['fm-move',english?'Move':'Переместить']]){
  fmEl(id).textContent=caption+arrow;fmEl(id).title=caption+' → '+destination;
 }
 if(fmEl('fm-count'))fmEl('fm-count').textContent=label;
 if(fmEl('fm-clear-selection'))fmEl('fm-clear-selection').hidden=!entries.length;
 for(const [id,allowed] of Object.entries(fmActions()))fmEl(id).disabled=fm.busy||!allowed;
}
function fmActivate(){fmPopulateNodes();if(!fm.loaded){fm.loaded=true;fmLoad('left');fmLoad('right');fmShareStatus()}}
async function fmPopulateNodes(){try{let d=await api('/api/cluster');sshNodeCache=d.ssh_nodes||[];for(const side of ['left','right']){let select=fmEl('fm-root-'+side);for(const x of [...select.querySelectorAll('option[data-node]')])x.remove();for(const n of sshNodeCache){let o=new Option('SSH · '+n.name,'node:'+n.id);o.dataset.node='1';select.append(o)}fmRender(side)}}catch(e){fmMsg(e.message)}}
async function fmLoad(side){
  const pane=fm[side], revision=(pane.revision||0)+1;
  pane.revision=revision;
  fmCloseMenu();
  pane.selected=null;
  pane.selection.clear();
  pane.anchor=null;
  pane.items=[];
  fmRender(side);
  const view=fmEl('fm-list-'+side);
  fmToolbar();
  view.textContent='Загрузка…';
  view.setAttribute('aria-busy','true');
  try {
    let items=[], message='';
    if(pane.kind==='node'){
      const node=sshNodeCache.find(x=>x.id===pane.node);
      const result=await api('/api/feature/node-files',{method:'POST',body:JSON.stringify({...sshAuth(node),path:pane.path})});
      items=result.items;
      message='SSH · '+result.base;
    }else if(pane.kind==='remote'){
      items=(await fmOp('list',{root:pane.root,path:pane.path})).items;
    }else if(pane.handle){
      for await(const [name,handle] of pane.handle.entries()){
        if(pane.revision!==revision)return;
        const file=handle.kind==='file'?await handle.getFile():null;
        items.push({name,handle,directory:!file,size:file?.size||0,modified:Math.floor((file?.lastModified||0)/1000)});
      }
    }
    if(pane.revision!==revision)return;
    pane.items=items;
    fmRender(side);
    if(message)fmMsg(message);
  }catch(error){
    if(pane.revision!==revision)return;
    view.textContent=error.message;
    fmMsg(error.message);
  }finally{
    if(pane.revision===revision)view.removeAttribute('aria-busy');
  }
}

function fmBreadcrumbs(side){
 const pane=fm[side],path=fmEl('fm-path-'+side),local=pane.kind==='local';
 const segments=local?pane.stack.map(entry=>entry.name):
  [fmEl('fm-root-'+side).selectedOptions[0]?.textContent||'/',...pane.path.split('/').filter(Boolean)];
 path.className='fm-crumbs';
 path.replaceChildren();
 segments.forEach((name,index)=>{
  const last=index===segments.length-1;
  const part=document.createElement(last?'strong':'button');
  part.textContent=name;
  if(last)part.setAttribute('aria-current','location');
  else{
   part.type='button';
   part.onclick=event=>{
    event.stopPropagation();fm.active=side;fmEl('fm-'+(side==='left'?'right':'left')).classList.remove('active');
    if(local){pane.stack=pane.stack.slice(0,index+1);pane.handle=pane.stack.at(-1).handle;}
    else pane.path=segments.slice(1,index+1).join('/');
    fmLoad(side);
   };
  }
  path.append(part);
 });
 fmEl('fm-up-'+side).disabled=segments.length<2;
}
function fmRender(side){
 const p=fm[side],root=fmEl('fm-list-'+side);
 root.replaceChildren();
 fmEl('fm-'+side).classList.toggle('active',fm.active===side);
 fmEl('fm-root-'+side).value=p.kind==='node'?'node:'+p.node:p.root;
 if(side==='right'){
  fmEl('fm-root-right').hidden=p.kind==='local';
  fmEl('fm-right-title').textContent=p.kind==='local'?'Это устройство':p.kind==='node'?'Удалённый Pi · просмотр':'Вторая панель Pi';
  fmEl('fm-upload-right').hidden=p.kind==='local';
 }
 fmBreadcrumbs(side);
 const entries=fmVisible(side),q=fmEl('fm-filter-'+side).value;
 const total=fmEl('fm-total-'+side);
 if(total)total.textContent=q?entries.length+' / '+p.items.length:String(p.items.length);
 if(!entries.length){
  const note=document.createElement('p');note.className='fm-local-note';
  note.textContent=p.kind==='local'&&!p.handle?'Выберите папку устройства или загрузите файлы на Pi.':(q?'Совпадений нет. Измените фильтр.':'Папка пуста.');
  root.append(note);return;
 }
 const fragment=document.createDocumentFragment();
 for(const item of entries){
  const row=document.createElement('div'),marked=p.selection.has(item.name);
  row.className='fm-row'+(marked?' selected':'');
  row.dataset.fileName=item.name;row.tabIndex=0;
  const mark=document.createElement('input');mark.type='checkbox';mark.checked=marked;
  mark.setAttribute('aria-label','Выбрать '+item.name);
  mark.onclick=event=>{event.stopPropagation();fmSelect(side,item,{toggle:true,range:event.shiftKey,focus:true});};
  const icon=document.createElement('span');icon.className='fm-icon';icon.textContent=item.symlink?'↪':item.directory?'📁':'📄';
  const info=document.createElement('div'),name=document.createElement('strong'),meta=document.createElement('small');
  name.textContent=item.name;
  meta.textContent=item.symlink?'Ссылка · недоступна':[(item.directory?'Папка':fmSize(item.size||0)),
   item.modified?new Date(item.modified*1000).toLocaleString():'',item.mode||''].filter(Boolean).join(' · ');
  info.append(name,meta);
  const actions=document.createElement('div');actions.className='fm-row-actions';
  if(item.directory){
   const open=document.createElement('button');open.className='fm-open-folder';open.type='button';open.textContent='Открыть ›';
   open.setAttribute('aria-label','Открыть папку '+item.name);
   open.onclick=event=>{event.stopPropagation();fm.active=side;fmOpen(side,item);};
   actions.append(open);
  }
  const more=document.createElement('button');more.type='button';more.className='fm-row-more';more.textContent='⋯';
  more.setAttribute('aria-label','Действия для '+item.name);
  more.onclick=event=>{event.stopPropagation();const rect=more.getBoundingClientRect();
   fmContext(side,item,rect.left,rect.bottom);};
  actions.append(more);row.append(mark,icon,info,actions);
  row.onclick=event=>{event.stopPropagation();fmSelect(side,item,{toggle:event.ctrlKey||event.metaKey,range:event.shiftKey,focus:true});};
  row.ondblclick=event=>{
   if(event.target.closest('button,input'))return;
   if(item.directory){fmOpen(side,item);return;}
   const available=fmActions();
   const action=['fm-preview','fm-edit','fm-download'].find(id=>available[id]);
   if(action)fmEl(action).click();
  };
  row.oncontextmenu=event=>{event.preventDefault();fmContext(side,item,event.clientX,event.clientY);};
  row.onkeydown=event=>{
   if(event.target!==row)return;
   if(event.key==='Enter'){event.preventDefault();fmOpen(side,item);}
   if(event.key===' '){event.preventDefault();fmSelect(side,item,{toggle:true,range:event.shiftKey,focus:true});}
   if(event.key==='ContextMenu'||(event.shiftKey&&event.key==='F10')){
    event.preventDefault();const rect=row.getBoundingClientRect();fmContext(side,item,rect.left+12,rect.bottom);
   }
   if((event.ctrlKey||event.metaKey)&&event.key.toLowerCase()==='a'){
    event.preventDefault();p.selection=new Set(entries.map(x=>x.name));fmSelect(side,item,{keep:true,focus:true});
   }
  };
  fragment.append(row);
 }
 root.append(fragment);
}
async function fmOpen(side,x){if(x.symlink)return fmMsg('Символические ссылки не открываются.');if(!x.directory){fmSelect(side,x);return}let p=fm[side];if(p.kind==='remote'||p.kind==='node')p.path=fmPath(p.path,x.name);else{p.stack.push({name:x.name,handle:x.handle});p.handle=x.handle}await fmLoad(side)}
async function fmUp(side){let p=fm[side];if(p.kind==='remote'||p.kind==='node')p.path=p.path.split('/').slice(0,-1).join('/');else if(p.stack.length>1){p.stack.pop();p.handle=p.stack[p.stack.length-1].handle}await fmLoad(side)}
function fmSelectedRemote(){let p=fmCurrent();if(p.kind!=='remote'||!p.selected)throw Error('Выберите элемент на панели Raspberry Pi.');if(p.selected.symlink)throw Error('Операции с символическими ссылками отключены.');return {root:p.root,path:fmPath(p.path,p.selected.name),item:p.selected}}
async function fmOp(op,data){return api('/api/fm/'+op,{method:'POST',body:JSON.stringify(data)})}
async function fmUploadFile(file,dest,onProgress=()=>{}){if(dest.kind==='node'){if(file.size>1048576)throw Error('Для SSH пока доступна загрузка файлов до 1 МиБ.');let bytes=new Uint8Array(await file.arrayBuffer()),raw='';for(let i=0;i<bytes.length;i+=8192)raw+=String.fromCharCode(...bytes.subarray(i,i+8192));let n=sshNodeCache.find(x=>x.id===dest.node);let d=await api('/api/feature/node-upload',{method:'POST',body:JSON.stringify({...sshAuth(n),path:dest.path,name:file.name,data:btoa(raw)})});fmMsg(d.message);return}if(dest.kind!=='remote')throw Error('Выберите папку Raspberry Pi как назначение.');let u=await fmOp('upload-begin',{root:dest.root,path:dest.path,name:file.name,size:file.size}),id=u.upload_id;try{let offset=0;while(offset<file.size){fmMsg('Загрузка «'+file.name+'»: '+Math.round(offset/file.size*100)+'%');let block=file.slice(offset,offset+u.chunk_size);let r=await fetch('/api/fm/chunk/'+encodeURIComponent(id),{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/octet-stream'},body:block});let x=await r.json();if(!r.ok)throw Error(x.error||'Ошибка загрузки');if(!Number.isInteger(x.offset)||x.offset<=offset)throw Error('Сервер не подтвердил получение блока');offset=x.offset;onProgress(offset,file.size)}await fmOp('upload-end',{upload_id:id});fmMsg('Загружен: '+file.name)}catch(e){try{await fmOp('upload-cancel',{upload_id:id})}catch(_){}throw e}}
async function fmUploadList(files,dest,side){for(const f of files){try{await fmUploadFile(f,dest)}catch(e){fmMsg(f.name+': '+e.message);break}}await fmLoad(side)}
function fmDownloadUrl(x){return '/api/fm/download?root='+encodeURIComponent(x.root)+'&path='+encodeURIComponent(x.path)}
function fmDownload(x){let a=document.createElement('a');a.href=fmDownloadUrl(x);a.download=x.item.name;document.body.append(a);a.click();a.remove()}
async function fmBatch(items,action,sides=[]){
 if(fm.busy||!items.length)return;
 fm.busy=true;fmToolbar();
 const failures=[];let done=0;
 try{
  for(const item of items){
   fmMsg((done+failures.length+1)+' / '+items.length+' · '+item.name);
   try{await action(item);done++;}catch(error){failures.push(item.name+': '+error.message);}
  }
  await Promise.all([...new Set(sides)].map(fmLoad));
 }finally{fm.busy=false;fmToolbar();}
 fmMsg('Готово: '+done+' из '+items.length+(failures.length?' · '+failures.slice(0,5).join(' · ')+
  (failures.length>5?' · ещё ошибок: '+(failures.length-5):''):''));
}
function fmProgress(title){
 const card=document.createElement('section');card.className='fm-transfer-progress';
 const heading=document.createElement('strong'),bar=document.createElement('progress');
 const detail=document.createElement('span');
 heading.textContent=title;bar.setAttribute('aria-label',title);detail.setAttribute('role','status');
 card.append(heading,bar,detail);
 fmEl('fm-message').after(card);
 return {card,render(message,done,total){
  detail.textContent=message;
  if(total>0){bar.max=total;bar.value=Math.min(total,done);}else bar.removeAttribute('value');
 }};
}
const fmDelay=ms=>new Promise(resolve=>setTimeout(resolve,ms));

async function fmTransfer(copy){
 const id=copy?'fm-copy':'fm-move';
 if(fm.busy||!fmActions()[id])return;
 const src={...fmCurrent()},dst={...fmOther()};
 const side=fm.active,other=side==='left'?'right':'left',items=fmEntries();
 if(!confirm((copy?'Копировать':'Переместить')+' '+items.length+' в «'+fmDestination(dst,other)+'»?'))return;
 document.querySelector('.fm-transfer-progress:not(.fm-media-progress)')?.remove();
 const progress=fmProgress(copy?'Копирование':'Перемещение');
 let index=0;
 await fmBatch(items,async item=>{
  const label=++index+' / '+items.length+' · '+item.name;
  const report=(done,total)=>progress.render(label+(total?' · '+fmSize(done)+' / '+fmSize(total):''),done,total);
  report(0,0);
  if(src.kind==='remote'&&dst.kind==='remote'){
   const {job}=await fmOp('transfer-job',{root:src.root,path:fmPath(src.path,item.name),dest_root:dst.root,dest_path:dst.path,op:copy?'copy':'move'});
   for(;;){
    const result=await fmOp('transfer-job',{job});
    if(result.phase==='failed')throw Error(result.error);
    if(result.phase==='complete')break;
    if(result.phase==='removing')progress.render(label+' · Удаляем исходный элемент',1,1);
    else report(result.done,result.total);
    await fmDelay(350);
   }
  }else if(src.kind==='local'){
   await fmUploadFile(await item.handle.getFile(),dst,report);
  }else{
   try{await dst.handle.getFileHandle(item.name);throw Error('Файл назначения уже существует.');}
   catch(error){if(error.name!=='NotFoundError')throw error;}
   const reply=await fetch(fmDownloadUrl({root:src.root,path:fmPath(src.path,item.name)}),{credentials:'same-origin'});
   if(!reply.ok||!reply.body)throw Error('Не удалось скачать файл.');
   const handle=await dst.handle.getFileHandle(item.name,{create:true});
   let received=0;
   await reply.body.pipeThrough(new TransformStream({transform(chunk,controller){
    received+=chunk.byteLength;report(received,item.size);controller.enqueue(chunk);
   }})).pipeTo(await handle.createWritable());
  }
 },copy?[other]:[side,other]);
 progress.render(fmEl('fm-message').textContent,1,1);
}
let fmMenu=null;
function fmCloseMenu(focus=false){
 if(!fmMenu)return;
 const {menu,trigger}=fmMenu;
 fmMenu=null;menu.remove();
 if(focus)trigger?.focus();
}
function fmContext(side,item,x,y){
 fmCloseMenu();
 fmSelect(side,item,{keep:true});
 const available=fmActions(),entries=fmEntries();
 const menu=document.createElement('div');menu.className='fm-context';
 menu.setAttribute('role','menu');menu.setAttribute('aria-label','Действия с файлами');
 const title=document.createElement('p');title.textContent=entries.length===1?item.name:'Выбрано: '+entries.length;menu.append(title);
 const add=(label,action,danger=false)=>{
  const button=document.createElement('button');button.type='button';button.textContent=label;
  button.setAttribute('role','menuitem');if(danger)button.className='fm-danger';
  button.onclick=()=>{fmCloseMenu(true);action();};menu.append(button);
 };
 if(entries.length===1&&item.directory&&!item.symlink)add('Открыть папку',()=>fmOpen(side,item));
 for(const [id,label] of [['fm-download','Скачать'],['fm-preview','Предпросмотр'],['fm-edit','Открыть текст'],
  ['fm-copy','Копировать в другую панель'],['fm-move','Переместить в другую панель'],
  ['fm-rename','Переименовать'],['fm-archive','Создать ZIP'],['fm-extract','Распаковать'],
  ['fm-chmod','Права доступа'],['fm-telegram','В Telegram'],['fm-share','Поделиться'],['fm-delete','Удалить']]){
  if(available[id]&&!fm.busy)add(label,()=>fmEl(id).click(),id==='fm-delete');
 }
 const trigger=fmEl('fm-list-'+side).querySelector('[data-file-name="'+CSS.escape(item.name)+'"]');
 (trigger?.closest('dialog[open]')||document.body).append(menu);
 fmMenu={menu,trigger};
 const margin=8;
 menu.style.left=Math.max(margin,Math.min(x,innerWidth-menu.offsetWidth-margin))+'px';
 menu.style.top=Math.max(margin,Math.min(y,innerHeight-menu.offsetHeight-margin))+'px';
 const controls=[...menu.querySelectorAll('button')];
 if(!controls.length){const notice=document.createElement('p');notice.textContent='Нет доступных действий';menu.append(notice);}
 menu.tabIndex=-1;(controls[0]||menu).focus();
 menu.onkeydown=event=>{
  if(event.key==='Escape'||event.key==='Tab'){
   event.preventDefault();event.stopPropagation();fmCloseMenu(true);
  }else if(['ArrowDown','ArrowUp','Home','End'].includes(event.key)&&controls.length){
   event.preventDefault();
   const current=controls.indexOf(document.activeElement);
   const index=event.key==='Home'?0:event.key==='End'?controls.length-1:
    (current+(event.key==='ArrowDown'?1:-1)+controls.length)%controls.length;
   controls[index].focus();
  }
 };
}
document.addEventListener('pointerdown',event=>{if(fmMenu&&!fmMenu.menu.contains(event.target))fmCloseMenu();});
addEventListener('resize',()=>fmCloseMenu());
for(const side of ['left','right']){fmEl('fm-'+side).addEventListener('click',()=>{if(fm.active!==side){fm.active=side;fmRender('left');fmRender('right');fmToolbar();}});fmEl('fm-up-'+side).onclick=()=>fmUp(side);fmEl('fm-filter-'+side).oninput=()=>fmRender(side);fmEl('fm-sort-'+side).onchange=()=>fmRender(side);fmEl('fm-root-'+side).onchange=e=>{let v=e.target.value;fm[side].kind=v.startsWith('node:')?'node':'remote';if(v.startsWith('node:'))fm[side].node=v.slice(5);else fm[side].root=v;fm[side].path='';fmLoad(side)};fmEl('fm-upload-'+side).onclick=()=>fmEl('fm-input-'+side).click();fmEl('fm-input-'+side).onchange=e=>{fmUploadList([...e.target.files],fm[side],side);e.target.value=''}}
fmEl('fm-local').onclick=async()=>{if(!window.showDirectoryPicker){fmMsg('Этот браузер не поддерживает выбор папки. Используйте «Загрузить файлы на Pi» и «Скачать».');return}try{let h=await window.showDirectoryPicker({mode:'readwrite'});fm.right.kind='local';fm.right.handle=h;fm.right.stack=[{name:h.name,handle:h}];fm.active='right';await fmLoad('right')}catch(e){if(e.name!=='AbortError')fmMsg('Не удалось открыть папку устройства: '+e.message)}};fmEl('fm-remote').onclick=()=>{fm.right.kind='remote';fm.right.path='';fm.right.handle=null;fm.right.stack=[];fm.active='right';fmLoad('right')};fmEl('fm-refresh').onclick=()=>Promise.all([fmLoad('left'),fmLoad('right')]);
for(const [id,op,label] of [['fm-mkdir','mkdir','Название папки'],['fm-newfile','touch','Название файла']])fmEl(id).onclick=async()=>{let p=fmCurrent();if(p.kind!=='remote')return fmMsg('Выберите панель Raspberry Pi.');let name=prompt(label);if(!name)return;try{let d=await fmOp(op,{root:p.root,path:p.path,name});fmMsg(d.message);fmLoad(fm.active)}catch(e){fmMsg(e.message)}};
fmEl('fm-rename').onclick=async()=>{try{let x=fmSelectedRemote(),name=prompt('Новое имя',x.item.name);if(!name)return;let d=await fmOp('rename',{root:x.root,path:x.path,name});fmMsg(d.message);fmLoad(fm.active)}catch(e){fmMsg(e.message)}};fmEl('fm-delete').onclick=()=>{
 const pane={...fmCurrent()},side=fm.active,items=fmEntries();
 if(!fmActions()['fm-delete']||!confirm('Удалить без корзины: '+items.length+'? '+items.slice(0,4).map(x=>x.name).join(', ')))return;
 fmBatch(items,item=>fmOp('delete',{root:pane.root,path:fmPath(pane.path,item.name)}),[side]);
};
fmEl('fm-copy').onclick=()=>fmTransfer(true);
fmEl('fm-move').onclick=()=>fmTransfer(false);
function fmSaveBlob(blob,name){
 const link=document.createElement('a'),url=URL.createObjectURL(blob);
 link.href=url;link.download=name;link.click();setTimeout(()=>URL.revokeObjectURL(url),5000);
}
fmEl('fm-download').onclick=()=>{
 const pane={...fmCurrent()};
 if(!fmActions()['fm-download'])return;
 fmBatch(fmEntries(),async item=>{
  if(pane.kind==='remote'){fmDownload({root:pane.root,path:fmPath(pane.path,item.name),item});return;}
  if(pane.kind==='local'){fmSaveBlob(await item.handle.getFile(),item.name);return;}
  const node=sshNodeCache.find(x=>x.id===pane.node);
  const data=await api('/api/feature/node-download',{method:'POST',body:JSON.stringify({...sshAuth(node),path:fmPath(pane.path,item.name)})});
  fmSaveBlob(new Blob([Uint8Array.from(atob(data.data),char=>char.charCodeAt(0))]),data.name);
 });
};
fmEl('fm-archive').onclick=async()=>{
 const pane={...fmCurrent()},side=fm.active,items=fmEntries();
 if(!fmActions()['fm-archive'])return;
 const name=prompt('Имя ZIP-архива',items.length===1?items[0].name+'.zip':'Выбранные файлы.zip');
 if(!name)return;
 await fmBatch([{name}],()=>fmOp('zip',{root:pane.root,path:pane.path,names:items.map(item=>item.name),name}),[side]);
};
fmEl('fm-extract').onclick=()=>{
 const pane={...fmCurrent()},side=fm.active,items=fmEntries();
 if(!fmActions()['fm-extract'])return;
 const folder=item=>item.name.replace(fmArchive,'')+'-files';
 const name=items.length===1?prompt('Папка для распаковки',folder(items[0])):null;
 if(items.length===1&&!name)return;
 if(items.length>1&&!confirm('Распаковать каждый архив в отдельную папку?'))return;
 fmBatch(items,item=>fmOp('extract',{root:pane.root,path:fmPath(pane.path,item.name),name:name||folder(item)}),[side]);
};
fmEl('fm-edit').onclick=async()=>{try{let x=fmSelectedRemote();if(x.item.directory)throw Error('Выберите файл.');let d=await fmOp('read',{root:x.root,path:x.path});fm.editor={root:x.root,path:x.path,modified:d.modified};fmEl('fm-editor-name').textContent=x.item.name;fmEl('fm-editor-text').value=d.text;fmEl('fm-editor').showModal()}catch(e){fmMsg(e.message)}};fmEl('fm-editor-save').onclick=async e=>{e.preventDefault();try{let d=await fmOp('write',{...fm.editor,text:fmEl('fm-editor-text').value});fmEl('fm-editor').close();fmMsg(d.message);fmLoad(fm.active)}catch(e){fmMsg(e.message)}};
fmEl('fm-telegram').onclick=async()=>{try{let x=fmSelectedRemote();if(x.item.directory)throw Error('Сначала создайте ZIP папки.');let t=await api('/api/telegram');if(!t.configured)throw Error('Сначала настройте Telegram в разделе уведомлений.');if(!confirm('Отправить «'+x.item.name+'» в настроенный Telegram-чат '+t.chat_id+'?'))return;fmMsg('Отправляем файл в Telegram…');let d=await fmOp('telegram',{root:x.root,path:x.path});fmMsg(d.message)}catch(e){fmMsg(e.message)}};
fmEl('fm-share').onclick=async()=>{try{let x=fmSelectedRemote();if(!confirm('Создать публичную ссылку на «'+x.item.name+'»? Любой, кто получит ссылку, сможет скачать содержимое.'))return;let d=await fmOp('share-start',{root:x.root,path:x.path,minutes:Number(fmEl('fm-share-time').value)});fmMsg(d.message);setTimeout(fmShareStatus,5000)}catch(e){fmMsg(e.message)}};async function fmShareStatus(){try{let d=await fmOp('share-status',{}),p=fmEl('fm-share-status');p.replaceChildren();if(!d.running){p.textContent=d.error||'Публикация не активна.';return}if(!d.url){p.textContent='Публикация запускается…';return}let a=document.createElement('a');a.href=d.url;a.target='_blank';a.rel='noopener noreferrer';a.textContent=d.url;p.append(a,document.createTextNode(' · до '+new Date(d.expires*1000).toLocaleString('ru-RU')))}catch(e){fmMsg(e.message)}}fmEl('fm-share-refresh').onclick=fmShareStatus;fmEl('fm-share-stop').onclick=async()=>{try{let d=await fmOp('share-stop',{});fmMsg(d.message);fmShareStatus()}catch(e){fmMsg(e.message)}};

fmEl('fm-preview').onclick=()=>{try{let x=fmSelectedRemote();if(x.item.directory||!/\.(png|jpe?g|gif|webp)$/i.test(x.item.name))throw Error('Выберите изображение PNG, JPEG, GIF или WebP.');if(x.item.size>10*1024*1024)throw Error('Изображение больше 10 МиБ.');fmEl('fm-image-name').textContent=x.item.name;fmEl('fm-image').src='/api/fm/preview?root='+encodeURIComponent(x.root)+'&path='+encodeURIComponent(x.path);fmEl('fm-image-dialog').showModal()}catch(e){fmMsg(e.message)}};

fmEl('fm-chmod').onclick=()=>{
 const pane={...fmCurrent()},side=fm.active,items=fmEntries();
 if(!fmActions()['fm-chmod'])return;
 const mode=prompt('Права доступа тремя цифрами, например 640 или 755');
 if(!mode||!confirm('Установить права '+mode+' для '+items.length+' элементов?'))return;
 fmBatch(items,item=>fmOp('chmod',{root:pane.root,path:fmPath(pane.path,item.name),mode}),[side]);
};
function fmMediaSetup(toolbar){
 const panel=document.createElement('details');panel.className='panel fm-media';
 panel.innerHTML='<summary>Подготовка USB и microSD</summary><p>Подключите флешку или microSD через USB-ридер. Для загрузочного носителя скачайте <a href="https://www.raspberrypi.com/software/operating-systems/" target="_blank" rel="noopener noreferrer">образ для вашей модели Raspberry Pi</a> и сохраните его в домашней папке Pi.</p><form><label>Накопитель<select name="disk" required></select></label><label>Действие<select name="operation"><option value="format">Форматировать в ext4</option><option value="image">Записать загрузочный образ</option></select></label><label data-volume>Раздел<select name="volume"></select></label><div data-image hidden><label>Путь от домашней папки<input name="image" placeholder="images/raspios.img.xz"></label><button type="button" class="button secondary small-btn" data-pick-image>Использовать выделенный образ из «Файлы»</button><label>SHA-256 распакованного образа (необязательно)<input name="sha256" maxlength="64"></label></div><label>Введите имя USB-диска для подтверждения<input name="confirm" required autocomplete="off"></label><div class="form-actions"><button type="submit" class="button primary">Начать</button><button type="button" class="button secondary" data-refresh>Обновить список</button></div></form><progress aria-label="Подготовка накопителя" hidden></progress><p role="status"></p>';
 toolbar.before(panel);
 const form=panel.querySelector('form'),fields=form.elements,status=panel.querySelector('[role=status]'),bar=panel.querySelector('progress');
 panel.querySelector('[data-pick-image]').onclick=()=>{
  const pane=fmCurrent(),items=fmEntries();
  if(pane.kind!=='remote'||pane.root!=='home'||items.length!==1||items[0].directory||items[0].symlink||!(/\.img(?:\.xz)?$/).test(items[0].name)){
   status.textContent='Выберите один файл .img или .img.xz в домашней папке Pi.';return;
  }
  fields.image.value=fmPath(pane.path,items[0].name);fields.sha256.value='';
  status.textContent='Выбран образ '+fields.image.value;
 };
 let disks=[],timer,revision=0;
 const stages={checking:'Проверяем содержимое образа…',preparing:'Проверяем накопитель и образ…',formatting:'Форматируем раздел…',writing:'Записываем образ…',verifying:'Читаем и проверяем записанный образ…',complete:'Готово. Накопитель можно извлечь после безопасного отключения.',failed:'Операция завершилась ошибкой'};
 function refreshVolumes(){
  const disk=disks.find(item=>item.id===fields.disk.value);
  fields.volume.replaceChildren(...(disk?.volumes||[]).map(v=>new Option(v.path+' · '+fmSize(v.size),v.path)));
  fields.confirm.value='';fields.confirm.placeholder=disk?.path.split('/').at(-1)||'';
 }
 async function load(){
  clearTimeout(timer);
  try{
   const mine=++revision;
   const result=await fmOp('media',{op:'status'});if(mine!==revision||!panel.open)return;
   const selected=fields.disk.value,volume=fields.volume.value;
   if(JSON.stringify(result.disks)!==JSON.stringify(disks)){
    disks=result.disks;
    fields.disk.replaceChildren(new Option('Выберите устройство',''),...disks.map(d=>new Option([d.path,d.model,fmSize(d.size)].filter(Boolean).join(' · '),d.id)));
    fields.disk.value=disks.some(d=>d.id===selected)?selected:'';refreshVolumes();
    if([...fields.volume.options].some(v=>v.value===volume))fields.volume.value=volume;
   }
   const job=result.job,busy=job.phase&&!['complete','failed'].includes(job.phase);
   form.querySelector('[type=submit]').disabled=!!busy||!disks.length;
   bar.hidden=!busy;
   if(job.total&&busy){bar.max=job.total;bar.value=job.done;}else bar.removeAttribute('value');
   status.textContent=job.phase?[job.disk,stages[job.phase],job.error].filter(Boolean).join(' · '):
    (disks.length?'Запись образа стирает весь выбранный диск. Форматирование стирает выбранный раздел.':'Подходящий USB-накопитель не найден. Диски, занятые системой или смонтированные вне Pi Control, скрыты.');
   if(busy&&job.total)status.textContent+=' · '+Math.floor(100*job.done/job.total)+'% · '+fmSize(job.done)+' / '+fmSize(job.total);
   if(panel.open)timer=setTimeout(load,busy?1000:5000);
  }catch(error){status.textContent=error.message;form.querySelector('[type=submit]').disabled=true;}
 }
 fields.disk.onchange=refreshVolumes;
 fields.operation.onchange=()=>{
  const image=fields.operation.value==='image';
  panel.querySelector('[data-image]').hidden=!image;panel.querySelector('[data-volume]').hidden=image;
  fields.image.required=image;
 };
 panel.ontoggle=()=>{clearTimeout(timer);revision++;if(panel.open)load();};
 panel.querySelector('[data-refresh]').onclick=load;
 form.onsubmit=async event=>{
  event.preventDefault();
  const disk=disks.find(item=>item.id===fields.disk.value),op=fields.operation.value;
  if(!disk)return;
  const target=op==='image'?disk.path:fields.volume.value;
  if(!confirm('Удалить данные на '+target+' и начать операцию?'))return;
  const button=form.querySelector('[type=submit]');button.disabled=true;
  try{
   await fmOp('media',{op,disk:disk.id,volume:fields.volume.value,confirm:fields.confirm.value.trim(),image:fields.image.value.trim(),sha256:fields.sha256.value.trim()});
   fields.confirm.value='';await load();
  }catch(error){status.textContent=error.message;button.disabled=false;}
 };
}
function fmToolbarLayout(){
 const toolbar=document.querySelector('#page-files .fm-toolbar');
 if(!toolbar||fmEl('fm-count'))return;
 fmMediaSetup(toolbar);
 const group=document.createElement('div');group.className='fm-tools-primary';
 const menu=document.createElement('details');menu.className='fm-tools-menu';
 const summary=document.createElement('summary');summary.textContent='Действия ▾';menu.append(summary);
 const actions=document.createElement('div');actions.className='fm-tools-actions';menu.append(actions);
 const selectAll=document.createElement('button');selectAll.type='button';selectAll.className='button secondary small-btn';
 selectAll.textContent='Выбрать все видимые';
 selectAll.onclick=()=>{
  const side=fm.active,items=fmVisible(side);
  if(items.length){
   fm[side].selection=new Set(items.map(item=>item.name));
   fmSelect(side,items[0],{keep:true});
  }
  menu.open=false;summary.focus();
 };
 actions.append(selectAll);
 const clear=document.createElement('button');clear.type='button';clear.id='fm-clear-selection';
 clear.className='button secondary small-btn';clear.textContent='Снять выделение';
 clear.onclick=()=>fmSelect(fm.active,null);
 const count=document.createElement('span');count.id='fm-count';count.setAttribute('aria-live','polite');
 for(const side of ['left','right']){
  const filter=fmEl('fm-filter-'+side);
  const bar=document.createElement('div');bar.className='fm-filter-bar';
  const total=document.createElement('output');total.id='fm-total-'+side;
  total.setAttribute('aria-label',document.documentElement.lang==='en'?'Visible items':'Видимые элементы');
  filter.before(bar);bar.append(filter,total);
 }
 for(const [id,label] of [['fm-refresh','Обновить'],['fm-mkdir','Новая папка'],['fm-download','Скачать'],['fm-copy','Копировать →'],['fm-move','Переместить →']]){
  const button=fmEl(id);button.textContent=label;group.append(button);
 }
 for(const id of ['fm-newfile','fm-preview','fm-edit','fm-rename','fm-chmod','fm-archive','fm-extract','fm-telegram','fm-share','fm-delete']){
  const button=fmEl(id);actions.append(button);
  button.addEventListener('click',()=>{menu.open=false;});
 }
 const bottom=fmEl('fm-selected').closest('.fm-bottom');
 if(bottom)bottom.hidden=true;
 toolbar.replaceChildren(group,menu,count,clear);fmToolbar();
}
if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',fmToolbarLayout,{once:true});else fmToolbarLayout();
