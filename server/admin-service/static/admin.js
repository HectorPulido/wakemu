/* Wakemu administration. All content is supplied by the authenticated API. */
'use strict';
const $ = (selector) => document.querySelector(selector);
const escapeHTML = (value) => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const number = value => new Intl.NumberFormat('en-US').format(Number(value || 0));
const date = value => value ? new Date(value).toLocaleString('en-US') : '—';
const status = (enabled, yes='Active', no='Inactive') => `<span class="badge ${enabled ? 'good' : ''}">${enabled ? yes : no}</span>`;
const pages = {
 dashboard:['Server overview',''],
 accounts:['Accounts','Manage access, characters, and account balances.'],
 maps:['Maps','Maps are ordered by player activity. Select one to view terrain and characters.'],
 characters:['Characters','Find characters, inspect inventories, and open player Adventures.'],
 settings:['Settings','Edit server configuration and apply service changes.'],
 profiler:['Performance','Review request timings, errors and World memory usage.'],
 articles:['Shop articles','Manage products, categories, and kama prices.'],
 categories:['Shop categories','Organize the in-game shop catalogue.'],
 objectives:['Objectives & missions','Tasks, achievements, recurring challenges, Almanax, and PvP missions.'],
 audit:['Change history','Review who changed accounts, maps, and shop settings.']
};
let pendingPlayerSearch='';
let session=null, page='dashboard', offset=0, search='', renderVersion=0, saveEditor=null, refreshTimer;
const unified=/\/admin\/(?:index\.html)?$/.test(location.pathname);
const sessionKey='wakemu.adventures.session';
let authVersion=0;
function playerToken(){
 try{return sessionStorage.getItem(sessionKey);}
 catch{return null;}
}
function returnToPlayer(clearToken=false){
 resetPanel();
 if(clearToken){
  try{sessionStorage.removeItem(sessionKey);}catch{/* Storage is unavailable. */}
 }
 location.replace('../player/');
}
async function api(path, options={}) {
 const version=authVersion;
 if(!session&&path!=='/session'&&(unified||path!=='/login'))throw new Error('Session unavailable.');
 const token=unified?playerToken():null;
 if(unified&&!token){
  returnToPlayer();
  throw new Error('Sign in to continue.');
 }
 const controller=new AbortController(), timer=setTimeout(()=>controller.abort(),20000);
 try {
  const headers={'Accept':'application/json',...(options.body ? {'Content-Type':'application/json'} : {})};
  if(token)headers.Authorization='Bearer '+token;
  if (options.method && options.method !== 'GET' && session?.csrf_token) headers['X-CSRF-Token']=session.csrf_token;
  const response=await fetch('./api'+path,{credentials:'same-origin',cache:'no-store',...options,headers,signal:controller.signal});
  const result=await response.json().catch(()=>({}));
  if(version!==authVersion)throw new Error('Session changed.');
  if(unified&&playerToken()!==token){
   returnToPlayer();
   throw new Error('Session changed.');
  }
  if(!response.ok){
   if(unified&&(response.status===401||response.status===403))returnToPlayer(response.status===401);
   else if(response.status===401&&path!=='/login')showLogin();
   throw new Error(result.error||result.message||`Could not complete the operation (${response.status}).`);
  }
  return result;
 } catch(error) { if(error.name==='AbortError') throw new Error('The server took too long to respond. Try again.'); throw error; }
 finally {clearTimeout(timer);}
}
function resetPanel(){
 ++authVersion;
 session=null;
 saveEditor=null;
 pendingPlayerSearch='';
 ++renderVersion;
 clearInterval(refreshTimer);
 $('#shell').hidden=true;
 $('#login').hidden=true;
 $('#session-check').hidden=true;
 $('#editor').close();
 $('#editor-fields').replaceChildren();
 $('#view').replaceChildren();
 $('#page-actions').replaceChildren();
 $('#identity').textContent='';
 $('#my-adventures').hidden=true;
}
function showLogin(){
 resetPanel();
 $('#login').hidden=false;
 $('#login-form input').focus();
}
function showShell(){
 $('#session-check').hidden=true;
 $('#login').hidden=true;
 $('#shell').hidden=false;
 $('#identity').textContent=session.username;
 $('#my-adventures').hidden=!(unified&&session.has_character);
 navigate();
 clearInterval(refreshTimer);
 refreshTimer=setInterval(()=>{
  if(page==='dashboard'&&!document.hidden&&!$('#editor').open&&!$('#view').matches(':focus-within'))load(true);
 },15000);
}
function toggleMenu(open){
 $('#navigation').classList.toggle('open',open);
 $('#menu-toggle').setAttribute('aria-expanded',String(open));
 $('#menu-toggle').textContent=open?'Close menu':'Menu';
}
$('#menu-toggle').onclick=()=>toggleMenu(!$('#navigation').classList.contains('open'));
$('#navigation').onclick=event=>{if(event.target.closest('a'))toggleMenu(false);};
$('.skip').onclick=event=>{event.preventDefault();$('#page-title').focus();};
document.addEventListener('keydown',event=>{
 if(event.key==='Escape'&&$('#navigation').classList.contains('open')){
  toggleMenu(false);
  $('#menu-toggle').focus();
 }
});
function notice(text,failed=false){const el=$('#notice');el.textContent=text;el.hidden=!text;el.classList.toggle('failed',failed);}
function table(columns, rows, empty='No records to display.') {
 if(!rows.length)return `<div class="empty"><strong>No results</strong>${escapeHTML(empty)}</div>`;
 return `<div class="table-scroll"><table><thead><tr>${columns.map(c=>`<th scope="col">${escapeHTML(c[0])}</th>`).join('')}</tr></thead><tbody>${rows.map(row=>`<tr>${columns.map(c=>`<td data-label="${escapeHTML(c[0])}"><div>${c[1](row)}</div></td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
}
const text = key => row => escapeHTML(row[key]);
function editButton(row,label='Edit'){return `<button class="quiet" data-edit="${escapeHTML(row.id)}">${label}</button>`;}
function pager(data){if(!(data.total>30||offset))return "";return `<div class="pagination"><span>${number(data.total)} records${data.total ? ` · ${offset+1}–${Math.min(offset+(data.items?.length||0),data.total)}` : ''}</span><div class="inline-actions"><button class="quiet" data-offset="${Math.max(0,offset-30)}" ${offset===0?'disabled':''}>Previous</button><button class="quiet" data-offset="${offset+30}" ${offset+30>=data.total?'disabled':''}>Next</button></div></div>`;}
function searchbar(placeholder){return `<form id="search-form" class="searchbar"><label>${escapeHTML(placeholder)}<input name="search" value="${escapeHTML(search)}" maxlength="100" type="search"></label><button type="submit">Search</button>${search?'<button class="quiet" type="button" id="clear-search">Clear</button>':''}</form>`;}
function navigate(){ toggleMenu(false);
 const next=location.hash.slice(1).split('?')[0];
 page=Object.hasOwn(pages,next)?next:'dashboard';
 document.title=pages[page][0]+' · Wakemu';
 offset=0;
 search=page==='characters'?pendingPlayerSearch:'';
 pendingPlayerSearch='';
 notice('');$('#page-title').textContent=pages[page][0];$('#page-description').textContent=pages[page][1];document.querySelectorAll('[data-page]').forEach(a=>{a.classList.toggle('active',a.dataset.page===page);if(a.dataset.page===page)a.setAttribute('aria-current','page');else a.removeAttribute('aria-current');});load();}
async function load(background=false){
 if(!session)return;const version=++renderVersion;
 if(!background)$('#view').innerHTML='<div class="loading" role="status">Loading…</div>';
 $('#page-actions').innerHTML=['accounts','articles','categories'].includes(page)?`<button class="primary" id="create">${{accounts:'Create account',articles:'Add article',categories:'Create category'}[page]}</button>`:'';
 if($('#create'))$('#create').onclick=()=>openRecord(null);
 try{
  if(page==='objectives'){if(objectiveTab==='policies'){await renderRewardPolicies(version);return;}if(objectiveTab==='ranking'){await renderObjectiveRanking(version);return;}if(objectiveTab==='profiles'){await renderChallengeProfiles(version);return;}await renderObjectives(version);return;}
  if(page==='settings'){await renderSettings(version);return;}
  if(page==='profiler'){const data=await api('/profiler');if(version!==renderVersion)return;renderProfiler(data);return;}
  if(page==='dashboard'){const data=await api('/dashboard');if(version!==renderVersion||(background&&$('#view').matches(':focus-within')))return;renderDashboard(data);return;}
  const path={accounts:'/accounts',characters:'/characters',maps:'/maps',articles:'/shop/articles',categories:'/shop/categories',audit:'/audit'}[page];
  const data=await api(`${path}?limit=30&offset=${offset}&search=${encodeURIComponent(search)}`);if(version!==renderVersion)return;
  const columns={
   accounts:[['Account',r=>`<strong>${escapeHTML(r.username)}</strong><br><small class="muted">#${escapeHTML(r.id)}</small>`],['Access',r=>r.banned?'<span class="badge">Banned</span>':status(r.online,'Online','Offline')],['Role',r=>r.is_admin?'Administrator':'Player'],['Characters',r=>number(r.character_count)],['Kamas',r=>number(r.kamas)],['',r=>editButton(r,'View account')]],
   characters:characterColumns(),
   maps:[['Map',r=>`<strong>${escapeHTML(r.name||'Unnamed')}</strong><br><small class="muted">#${escapeHTML(r.id)}</small>`],['Characters',r=>number(r.character_count)],['Online',r=>number(r.online_count)],['Terrain',r=>r.installed_geometry?'Installed':'Unavailable'],['Content',r=>`${number(r.monster_groups_count)} groups · ${number(r.resources_count)} resources`],['',r=>editButton(r,'View map')]],
   articles:[['Article',r=>`<strong>${escapeHTML(r.name)}</strong><br><small class="muted">Item #${escapeHTML(r.item_ref)}</small>`],['Category',text('category')],['Price',r=>`${number(r.price_kamas)} kamas`],['Units',r=>number(r.quantity)],['Status',r=>status(r.enabled)],['',editButton]],
   categories:[['Category',r=>`<strong>${escapeHTML(r.name)}</strong><br><small class="muted">${escapeHTML(r.key)}</small>`],['Description',text('description')],['Order',text('sort_order')],['Status',r=>status(r.enabled)],['',editButton]],
   audit:[['Date',r=>escapeHTML(date(r.created_at))],['Operator',text('operator')],['Action',text('action')],['Record',text('target')],['Changes',r=>`<details><summary>View details</summary><pre class="audit-data">${escapeHTML(JSON.stringify({before:r.before_data,after:r.after_data},null,2))}</pre></details>`]],

  }[page];
  $('#view').innerHTML=(page==='audit'?'':searchbar({accounts:'Username',characters:'Character or account name',maps:'Map name or ID',articles:'Name or identifier',categories:'Name or key'}[page]))+`<section class="panel">${table(columns,data.items||[],page==='audit'?'Saved changes will appear here.':'Check the spelling or try a shorter search.')}${pager(data)}</section>`+(page==='articles'?'<p class="muted">Units are the quantity delivered per purchase. Stock is unlimited. Prices use the same kama balance as the game.</p>':'');
  if($('#clear-search'))$('#clear-search').onclick=()=>{search='';offset=0;load();};
  if($('#search-form'))$('#search-form').onsubmit=e=>{e.preventDefault();search=new FormData(e.target).get('search').trim();offset=0;load();};
  document.querySelectorAll('[data-offset]').forEach(b=>b.onclick=()=>{offset=Number(b.dataset.offset);load();});
  bindCharacterButtons();
  document.querySelectorAll('[data-edit]').forEach(b=>b.onclick=()=>openRecord(data.items.find(r=>String(r.id)===b.dataset.edit)));
 }catch(error){if(version===renderVersion){$('#view').innerHTML='<section class="panel"><div class="empty"><strong>Could not load information</strong>Use Refresh to try again.</div></section>';notice(error.message,true);}}
}
function renderDashboard(data){
 const counts=data.counts||{};
 const online=data.online||[];
 const services=Object.entries(data.services||{});
 const labels={world:'World',web:'Web',shop:'Shop',objectives:'Objectives'};
 const changes=(data.recent_audit||[]).slice(0,4);
 const metrics=[
  ['Players online',counts.online],['Active fights',counts.active_fights],
  ['Characters',counts.characters],['Accounts',counts.accounts]
 ];
 const query=$('#player-lookup input')?.value||'';
 $('#view').innerHTML=`
  <section class="metrics" aria-label="Server summary">
   ${metrics.map(([label,value])=>`<div class="metric"><span>${label}</span><strong>${value==null?'—':number(value)}</strong></div>`).join('')}
  </section>
  <div class="overview-grid">
   <section class="panel">
    <div class="panel-heading"><h2>Online players</h2><a href="#characters">All characters</a></div>
    <div class="overview-search">
     <form class="searchbar" id="player-lookup">
      <input name="search" type="search" maxlength="100" aria-label="Find any character or account" placeholder="Character or account name" value="${escapeHTML(query)}">
      <button class="primary" type="submit">Find player</button>
     </form>
    </div>
    ${online.length?table([
     ['Character',r=>`<strong>${escapeHTML(r.name)}</strong><br><small class="muted">${escapeHTML(r.username)}</small>`],
     ['Level',r=>number(r.level)],['Location',locationCell],
     ['',r=>`<button type="button" class="quiet" data-character="${escapeHTML(r.character_id??r.id)}">Manage</button>`]
    ],online):'<div class="empty"><strong>No players online</strong>Use the search above to find offline characters.</div>'}
    ${online.length?'<p class="session-note">Up to 100 sessions appear here. After a crash, a session may remain visible for five minutes.</p>':''}
   </section>
   <div class="overview-side">
    <section class="panel">
     <div class="panel-heading"><h2>Service health</h2><a href="#profiler">Performance</a></div>
     <ul class="services">${services.map(([key,value])=>`
      <li>${escapeHTML(labels[key]||key)}<span class="badge ${value.ok?'good':'down'}">${value.ok?'Available':'Unavailable'}</span></li>`).join('')||'<li>Status unavailable</li>'}
     </ul>
    </section>
    ${changes.length?`<section class="panel">
     <div class="panel-heading"><h2>Recent changes</h2><a href="#audit">History</a></div>
     <ul class="change-list">${changes.map(row=>`<li>${escapeHTML(String(row.action||'').replaceAll('_',' '))} · ${escapeHTML(row.target)}
      <small>${escapeHTML(row.operator)} · ${escapeHTML(date(row.created_at))}</small></li>`).join('')}</ul>
    </section>`:''}
   </div>
  </div>`;
 $('#page-description').textContent='Last updated at '+new Date().toLocaleTimeString('en-US');
 $('#player-lookup').onsubmit=event=>{
  event.preventDefault();
  pendingPlayerSearch=event.target.elements.search.value.trim();
  location.hash='characters';
 };
 bindCharacterButtons();
}
function field(name,label,value='',options={}){const id='field-'+name;const cls=options.wide?' class="field-wide"':'';if(options.type==='checkbox')return `<label${cls}><input id="${id}" name="${name}" type="checkbox" ${value?'checked':''}>${escapeHTML(label)}</label>`;let control;if(options.choices)control=`<select id="${id}" name="${name}">${options.choices.map(c=>`<option value="${escapeHTML(c[0])}" ${String(c[0])===String(value)?'selected':''}>${escapeHTML(c[1])}</option>`).join('')}</select>`;else if(options.type==='textarea')control=`<textarea id="${id}" name="${name}">${escapeHTML(value)}</textarea>`;else control=`<input id="${id}" name="${name}" type="${options.type||'text'}" value="${escapeHTML(value)}" ${options.required?'required':''} ${options.min!==undefined?`min="${options.min}"`:''} ${options.max!==undefined?`max="${options.max}"`:''} ${options.type==='password'?'autocomplete="new-password"':''}>`;return `<label${cls}>${escapeHTML(label)}${control}${options.note?`<span class="field-note">${escapeHTML(options.note)}</span>`:''}</label>`;}
async function openRecord(row){if(page==='characters')return openCharacter(row.id);const kind=page;const recordID=row?.id;notice('');$('#editor-form button[type=submit]').hidden=false;$('#cancel-editor').textContent='Cancel';try{
 let detail=row||{},extra='';
 if(row&&['accounts','maps'].includes(kind))detail=await api(`/${kind}/${recordID}`);
 let fields='',title='';
 if(kind==='accounts'){
 title=row?`Account: ${detail.username}`:'Create account';fields=field('username','Username',detail.username||'',{required:true})+field('password',row?'New password (optional)':'Password','',{type:'password',required:!row})+field('kamas','Kama balance',detail.kamas||0,{type:'number',min:0,max:2147483647,required:true})+field('is_admin','Administrator permissions',detail.is_admin,{type:'checkbox'});
 if(row){extra=`<details class="action-section"><summary>${detail.banned?'Account banned · manage access':'Manage account access'}</summary><p>${detail.banned?'Banned'+(detail.ban?.expires_at?' until '+escapeHTML(new Date(detail.ban.expires_at).toLocaleString("en-US")):' permanently'):'Access allowed'}${detail.ban?' · '+escapeHTML(detail.ban.reason):''}</p><label>Reason<textarea id="ban-reason" maxlength="1000"></textarea></label><label>Ban until (local time; leave empty for permanent)<input id="ban-expiry" type="datetime-local"></label><div class="inline-actions"><button type="button" class="danger" id="ban-account">Ban account</button>${detail.banned?'<button type="button" id="unban-account">Unban account</button>':''}</div><p class="muted">Banning revokes all tokens and disconnects active sessions. Unbanning requires a new login.</p></details><h2>Account characters</h2>${table([['Name',text('name')],['Level',text('level')],['Location',locationCell],['',r=>`<button type="button" class="quiet" data-character="${escapeHTML(r.id)}">Manage character</button>`]],detail.characters||[],'This account has no characters.')}<p class="muted">The player must be offline before editing an account.</p>`;}
 }else if(kind==='maps'){
 title=detail.name||`Map #${recordID}`;fields=field('name','Administrative name',detail.name_source==='operator'?detail.name:'',{wide:true,note:'Optional display name override.'})+field('notes','Notes',detail.notes||'',{type:'textarea',wide:true});extra=renderMapDetail(detail);
 }else if(kind==='categories'){
 title=row?'Edit category':'Create category';fields=field('key','Key',detail.key||'',{required:true,note:'Unique identifier, for example: weapons.'})+field('name','Display name',detail.name||'',{required:true})+field('description','Description',detail.description||'',{type:'textarea',wide:true})+field('sort_order','Order',detail.sort_order||0,{type:'number',required:true})+field('enabled','Visible in the shop',detail.enabled??true,{type:'checkbox'});
 }else if(kind==='articles'){
 const categories=await allCategories();title=row?'Edit article':'Add article';fields=field('key','Key',detail.key||'',{required:true})+field('name','Display name',detail.name||'',{required:true})+`<div class="field-wide"><label>Search game items<input id="item-search" type="search" placeholder="Name or reference, for example 2027"></label><div id="item-results" hidden class="results"></div></div>`+field('item_ref','Item reference',detail.item_ref||'',{type:'number',required:true,min:1,max:2147483647})+field('category','Category',detail.category||'items',{choices:(categories.items||[]).map(c=>[c.key,c.name+(c.enabled?'':' (inactive)')])})+field('quantity','Units per purchase',detail.quantity||1,{type:'number',required:true,min:1,max:32767})+field('price_kamas','Price in kamas',detail.price_kamas||1000,{type:'number',required:true,min:1,max:2147483647})+field('description','Description',detail.description||'',{type:'textarea',wide:true})+field('enabled','Available for purchase',detail.enabled??true,{type:'checkbox',wide:true});
 }
 $('#editor-title').textContent=title;$('#editor-fields').innerHTML=`<div class="field-grid">${fields}</div>${extra}`;$('#editor-error').textContent='';$('#editor-form button[type=submit]').disabled=false;
 saveEditor=async form=>{const body=Object.fromEntries(new FormData(form));for(const name of ['kamas','sort_order','item_ref','quantity','price_kamas'])if(name in body)body[name]=Number(body[name]);for(const name of ['is_admin','enabled'])if(form.elements[name])body[name]=form.elements[name].checked;if(row&&body.password==='')delete body.password;const path={accounts:'/accounts',characters:'/characters',maps:'/maps',articles:'/shop/articles',categories:'/shop/categories'}[kind];await api(path+(recordID!=null?'/'+encodeURIComponent(recordID):''),{method:recordID!=null?'PATCH':'POST',body:JSON.stringify(body)});$('#editor').close();await load();notice(recordID!=null?'Changes saved.':'Record created.');};
 showEditor();
 bindCharacterButtons();
 if(kind==='accounts'&&row){for(const action of ['ban','unban']){const button=$('#'+action+'-account');if(button)button.onclick=async()=>{button.disabled=true;$('#editor-error').textContent='';try{const reason=$('#ban-reason').value.trim();if(!reason)throw new Error('Enter a reason.');const body={reason};if(action==='ban'){const expiry=$('#ban-expiry').value;body.expires_at=expiry?new Date(expiry).toISOString():null;}await api('/accounts/'+recordID+'/'+action,{method:'POST',body:JSON.stringify(body)});$('#editor').close();await load();notice(action==='ban'?'Account banned.':'Account access restored.');}catch(error){$('#editor-error').textContent=error.message;}finally{button.disabled=false;}};}}
 if(kind==='maps')bindMapActions(detail);
 if(kind==='articles'){let timeout,itemVersion=0;$('#item-search').oninput=e=>{clearTimeout(timeout);const query=e.target.value.trim();const version=++itemVersion;if(!query){$('#item-results').hidden=true;return;}timeout=setTimeout(async()=>{const results=$('#item-results');results.hidden=false;results.textContent='Searching…';try{const data=await api('/items?search='+encodeURIComponent(query)+'&limit=20');if(version!==itemVersion)return;results.innerHTML=(data.items||[]).map(item=>`<button type="button" data-ref="${escapeHTML(item.reference)}" data-name="${escapeHTML(item.name)}" data-maximum="${escapeHTML(item.maximum)}">${escapeHTML(item.name)} <span class="muted">#${escapeHTML(item.reference)}</span></button>`).join('')||'<p class="muted">No items found.</p>';results.querySelectorAll('button').forEach(b=>b.onclick=()=>{formSet('item_ref',b.dataset.ref);$('#field-quantity').max=Math.min(Number(b.dataset.maximum)||32767,32767);if(!$('#field-name').value)formSet('name',b.dataset.name);results.hidden=true;$('#item-search').value=b.dataset.name;});}catch(error){results.textContent=error.message;}},300);};}
 }catch(error){notice(error.message,true);}}
async function allCategories(){const result={items:[]};let next=0;while(true){const data=await api('/shop/categories?limit=100&offset='+next);result.items.push(...(data.items||[]));next+=data.items?.length||0;if(next>=data.total||!data.items?.length)break;}return result;}
function showEditor(){
 const dialog=$('#editor');
 if(!dialog.open)dialog.showModal();
 dialog.scrollTop=0;
}
function formSet(name,value){$('#editor-form').elements[name].value=value;}
$('#editor-form').onsubmit=async event=>{event.preventDefault();if(!saveEditor)return;const button=event.target.querySelector('button[type=submit]');button.disabled=true;$('#editor-error').textContent='';try{if(saveEditor)await saveEditor(event.target);}catch(error){$('#editor-error').textContent=error.message;}finally{button.disabled=false;}};
$('#close-editor').onclick=$('#cancel-editor').onclick=()=>$('#editor').close();
if(!unified)$('#login-form').onsubmit=async event=>{event.preventDefault();const button=event.target.querySelector('button');button.disabled=true;$('#login-error').textContent='';try{session=await api('/login',{method:'POST',body:JSON.stringify(Object.fromEntries(new FormData(event.target)))});event.target.reset();showShell();}catch(error){$('#login-error').textContent=error.message;}finally{button.disabled=false;}};
$('#logout').onclick=async()=>{
 $('#logout').disabled=true;
 try{
  await api('/logout',{method:'POST'});
  if(unified)returnToPlayer(true);
  else showLogin();
 }catch(error){notice(error.message,true);}
 finally{$('#logout').disabled=false;}
};
$('#refresh').onclick=()=>{notice('');load();};window.addEventListener('hashchange',()=>{if(session)navigate();});
async function verifySession(){
 resetPanel();
 const version=authVersion;
 $('#session-check').hidden=false;
 $('#session-check p').textContent='Checking your session…';
 $('#retry-session').hidden=true;
 try{
  const current=await api('/session');
  if(version!==authVersion)return;
  if(!current.username||!current.csrf_token)throw new Error('Invalid session.');
  session=current;
  showShell();
 }catch{
  if(version!==authVersion)return;
  if(!unified){showLogin();return;}
  $('#session-check p').textContent='Could not verify your session. Check your connection and try again.';
  $('#retry-session').hidden=false;
 }
}
$('#retry-session').onclick=verifySession;
window.addEventListener('pagehide',resetPanel);
window.addEventListener('pageshow',event=>{if(event.persisted)verifySession();});
function locationCell(r){return `<span class="location"><strong>${escapeHTML(r.map_name||'Map #'+r.map_id)}</strong><br><small class="muted">${escapeHTML(r.x??'—')}, ${escapeHTML(r.y??'—')}, ${escapeHTML(r.z??0)} · instance ${escapeHTML(r.instance_id??0)}</small></span>`;}
function characterColumns(){return [['Character',r=>`<strong>${escapeHTML(r.name)}</strong><br><small class="muted">#${escapeHTML(r.id)} · ${escapeHTML(r.username||'Account #'+r.account_id)}</small>`],['Level',r=>number(r.level)],['Session',r=>status(r.online,'Online','Offline')],['Location',locationCell],['',r=>`<button type="button" class="quiet" data-character="${escapeHTML(r.id)}">Manage character</button>`]];}
function bindCharacterButtons(){document.querySelectorAll('[data-character]').forEach(b=>b.onclick=()=>openCharacter(b.dataset.character));}
function detailsGrid(entries){return `<dl class="detail-list">${entries.map(([label,value])=>`<div><dt>${escapeHTML(label)}</dt><dd>${escapeHTML(value??'—')}</dd></div>`).join('')}</dl>`;}
function setupItemSearch(inputID,resultID,onSelect){let timer,version=0;$(inputID).oninput=e=>{clearTimeout(timer);const query=e.target.value.trim(),v=++version;const result=$(resultID);if(!query){result.hidden=true;return;}timer=setTimeout(async()=>{result.hidden=false;result.textContent='Searching…';try{const data=await api('/items?search='+encodeURIComponent(query)+'&limit=20');if(v!==version)return;result.innerHTML=(data.items||[]).map(item=>`<button type="button" data-ref="${escapeHTML(item.reference)}" data-maximum="${escapeHTML(item.maximum)}" data-name="${escapeHTML(item.name)}">${escapeHTML(item.name)} <span class="muted">#${escapeHTML(item.reference)}</span></button>`).join('')||'<p>No items found.</p>';result.querySelectorAll('button').forEach(b=>b.onclick=()=>{onSelect(b.dataset);result.hidden=true;$(inputID).value=b.dataset.name;});}catch(error){result.textContent=error.message;}},250);};}
const worldOperations=new Map();
async function submitWorldAction(characterID,action,body,button){const output=$('#world-action-status'),key=String(characterID)+':'+action;let operation=worldOperations.get(key);if(operation&&JSON.stringify(operation.body)!==JSON.stringify(body)){output.hidden=false;output.textContent='A previous command is unresolved. Check its status before submitting a different command.';body=operation.body;}if(!operation){operation={body:structuredClone(body),request_id:crypto.randomUUID(),handle:null};worldOperations.set(key,operation);}button.disabled=true;output.hidden=false;output.textContent=operation.handle?'Checking command status…':'Submitting command…';let terminal=false;try{let receipt=operation.handle?await api('/actions/'+encodeURIComponent(operation.handle)):await api(`/characters/${characterID}/${action}`,{method:'POST',body:JSON.stringify({...operation.body,request_id:operation.request_id})});operation.handle=receipt.handle||receipt.id||receipt.action_id||operation.handle;for(let tries=0;tries<60;tries++){if(receipt.status==='completed'){terminal=true;worldOperations.delete(key);output.textContent='Completed by the world server. '+(receipt.result?.message||'');return;}if(['failed','cancelled'].includes(receipt.status)){terminal=true;worldOperations.delete(key);throw new Error(receipt.error||receipt.result?.error||'The world server rejected this command.');}output.textContent=`Command ${receipt.status||'pending'}. Waiting for the world server…`;if(!operation.handle)throw new Error('The server returned no command receipt.');await new Promise(resolve=>setTimeout(resolve,1000));receipt=await api('/actions/'+encodeURIComponent(operation.handle));}output.textContent='Still pending. Receipt: '+operation.handle+'. Use Check status to continue waiting; the command will not be submitted again.';}catch(error){output.textContent=error.message+(terminal?'':operation.handle?' Receipt: '+operation.handle+'. Use Check status to resume.':' Submission status is unknown. Retry will reuse the same request identifier.');}finally{button.disabled=false;button.textContent=terminal?(action==='items'?'Deliver item':'Teleport character'):operation.handle?'Check status':'Retry same command';}}

function bindAdventuresLaunch(characterID){
 const button=$('#open-adventures'),panel=$('#adventures-link-panel'),input=$('#adventures-player-link'),output=$('#adventures-link-status'),copy=$('#copy-adventures-link');
 let playerURL=null;
 function openPlayer(){
  // An opener would give a same-origin player tab a copy of the operator's sessionStorage.
  window.open(playerURL,'_blank','noopener,noreferrer');
 }
 button.onclick=async()=>{
  if(playerURL){openPlayer();return;}
  let popup=null;
  if(!unified){
   try{popup=window.open('about:blank','_blank');if(popup)popup.opener=null;}catch(_){/* The link remains available below. */}
  }
  button.disabled=true;button.textContent='Creating player link…';
  try{
   const result=await api('/objectives/player-launch',{method:'POST',body:JSON.stringify({character_id:Number(characterID)})});
   if(typeof result.url!=='string'||!result.url)throw new Error('The server returned no player link.');
   const url=new URL(result.url,window.location.origin);
   if(!['http:','https:'].includes(url.protocol)||!['/player','/player/'].includes(url.pathname))throw new Error('The server returned an invalid player link.');
   playerURL=url.href;input.value=playerURL;panel.hidden=false;
   output.textContent='Valid for '+number(result.valid_days||30)+' days. This link gives access to this account’s Adventures; share it only with the player.';
   if(popup&&!popup.closed)popup.location.replace(playerURL);
   else openPlayer();
  }catch(error){if(popup&&!popup.closed)popup.close();$('#editor-error').textContent=error.message;}
  finally{button.disabled=false;button.textContent='Open Adventures';}
 };
 copy.onclick=async()=>{
  if(!playerURL)return;
  try{await navigator.clipboard.writeText(playerURL);output.textContent='Player link copied.';}
  catch(_){input.focus();input.select();output.textContent='Select and copy the player link above.';}
 };
}

async function openCharacter(id,destination=null){try{const r=await api('/characters/'+encodeURIComponent(id));
 const allowActions=r.online===true && r.world_actions_configured===true;
 $('#editor-title').textContent='Character: '+r.name;$('#editor-error').textContent='';$('#editor-fields').innerHTML=detailsGrid([['Account',r.username||r.account_id],['Level',r.level],['Session',r.online?'Online':'Offline'],['Map',r.map_name||'#'+r.map_id],['Coordinates',`${r.x}, ${r.y}, ${r.z??0}`],['Position source',r.position_source||'PostgreSQL'],['Instance',r.instance_id]])+`<section class="action-section"><h3>Player Adventures</h3><p class="muted">Open this account’s achievements, missions and weekly challenges. The reusable link works for 30 days, including while the account is offline.</p><button type="button" class="primary" id="open-adventures">Open Adventures</button><div id="adventures-link-panel" hidden><label>Reusable player link<input id="adventures-player-link" type="text" readonly spellcheck="false" autocomplete="off"></label><button type="button" class="quiet" id="copy-adventures-link">Copy link</button><p id="adventures-link-status" class="muted" role="status"></p></div></section>
 ${allowActions?`<details class="action-section"><summary>Deliver an item</summary><p class="muted">Select a game item and quantity. Delivery is confirmed by the world server.</p><label>Find item<input id="grant-item-search" type="search" placeholder="Item name or reference"></label><div id="grant-item-results" class="results" hidden></div><div class="inline-actions">${field('grant_ref','Item reference','',{type:'number',min:1,required:true})}${field('grant_quantity','Quantity',1,{type:'number',min:1,max:32767})}<button type="button" class="primary" id="grant-item">Deliver item</button></div></details>
  <details class="action-section" ${destination?'open':''}><summary>Teleport character</summary><p class="muted">Search a map for a validated destination, or enter exact coordinates.</p><label>Find destination map<input id="destination-search" type="search" placeholder="Map name or ID"></label><div id="destination-results" class="results" hidden></div><div class="field-grid">${field('teleport_map','Map ID',destination?.map_id??r.map_id,{type:'number',min:1})}${field('teleport_x','X',destination?.x??r.x,{type:'number'})}${field('teleport_y','Y',destination?.y??r.y,{type:'number'})}${field('teleport_z','Z',destination?.z??r.z??0,{type:'number'})}</div><button type="button" class="primary" id="teleport-character">Teleport character</button></details><p id="world-action-status" class="action-status" role="status" hidden></p>`:''}
 <details class="action-section"><summary>Inventory · ${number(r.inventory?.length)} entries</summary>${table([['Item reference',text('reference')],['Quantity',r=>number(r.quantity)],['Container',text('container')],['Slot',text('slot')]],r.inventory||[],'No inventory items recorded.')}</details>`;$('#editor-form button[type=submit]').hidden=true;$('#cancel-editor').textContent='Close';showEditor();saveEditor=null;
 bindAdventuresLaunch(id);
 if(!allowActions)return;
 for(const [action,buttonID] of [['items','#grant-item'],['teleport','#teleport-character']]){const operation=worldOperations.get(String(id)+':'+action);if(operation)$(buttonID).textContent=operation.handle?'Check status':'Retry same command';}
setupItemSearch('#grant-item-search','#grant-item-results',d=>{formSet('grant_ref',d.ref);$('#field-grant_quantity').max=Math.min(Number(d.maximum)||32767,32767);});
$('#grant-item').onclick=e=>{const pending=worldOperations.get(String(id)+':items');if(pending){submitWorldAction(id,'items',pending.body,e.target);return;}const item_ref=Number($('#field-grant_ref').value),quantity=Number($('#field-grant_quantity').value);if(!Number.isInteger(item_ref)||item_ref<1||!Number.isInteger(quantity)||quantity<1){$('#editor-error').textContent='Choose a valid item and quantity.';return;}submitWorldAction(id,'items',{item_ref,quantity},e.target);};
$('#teleport-character').onclick=e=>submitWorldAction(id,'teleport',worldOperations.get(String(id)+':teleport')?.body||Object.fromEntries(['map','x','y','z'].map(k=>[k==='map'?'map_id':k,Number($('#field-teleport_'+k).value)])),e.target);
let timer,version=0;$('#destination-search').oninput=e=>{clearTimeout(timer);const query=e.target.value.trim(),v=++version;timer=setTimeout(async()=>{const output=$('#destination-results');output.hidden=false;output.textContent='Searching…';try{const data=await api('/maps?search='+encodeURIComponent(query)+'&limit=15');if(v!==version)return;output.innerHTML=(data.items||[]).map(m=>`<button type="button" data-map="${escapeHTML(m.id)}">${escapeHTML(m.name)} <small>#${escapeHTML(m.id)}</small></button>`).join('')||'No destinations found.';output.querySelectorAll('button').forEach(b=>b.onclick=async()=>{try{const m=await api('/maps/'+b.dataset.map);const point=m.destinations?.[0]||m.default_spawn||m.spawn||m.teleport_destination||m.walkable_cells?.[0];formSet('teleport_map',m.id);if(point){for(const k of ['x','y','z'])formSet('teleport_'+k,point[k]??0);}output.hidden=true;$('#destination-search').value=m.name;$('#editor-error').textContent=point?'':'Enter a valid walkable cell for this map.';}catch(error){$('#editor-error').textContent=error.message;}});}catch(error){output.textContent=error.message;}},250);};
}catch(error){notice(error.message,true);}}
function renderProfiler(data){if(data.available===false){$('#view').innerHTML=`<section class="panel"><div class="empty"><strong>Profiler unavailable</strong>${escapeHTML(data.reason||data.message||data.error||'No profiler is connected to this server.')}</div></section>`;return;}const report=data.report||{},state=data.status||{},world=state.world||{},sampling=report.sampling||{};const metrics=[['Recorder',data.status?(state.running?'Recording':'Idle'):'Unavailable'],['World memory',world.rss_bytes?`${(world.rss_bytes/1048576).toFixed(1)} MiB`:'—'],['Threads',world.threads??sampling.threads??'—'],['Sample rate',state.sample_rate?`${state.sample_rate} Hz`:'—']];const ms=v=>Number(v??0).toFixed(2);$('#view').innerHTML=`<section class="metrics">${metrics.map(([k,v])=>`<div class="metric"><span>${escapeHTML(k)}</span><strong>${escapeHTML(v)}</strong></div>`).join('')}</section>${state.last_error||data.error?`<p class="error">${escapeHTML(state.last_error||data.error)}</p>`:''}<section class="panel"><div class="panel-heading"><h2>Feature timings</h2><span class="badge">${number(report.elapsed_seconds)} seconds observed</span></div>${table([['Feature',text('name')],['Calls',r=>number(r.count)],['Total wall (ms)',r=>ms(r.total_ms??r.total_wall_seconds*1000)],['CPU (ms)',r=>ms(r.cpu_ms??r.total_cpu_seconds*1000)],['Wait (ms)',r=>ms(r.wait_ms)],['P95 (ms)',r=>ms(r.p95_ms)],['Max (ms)',r=>ms(r.max_ms)],['Errors',r=>number(r.errors)]],report.features||[],'No feature measurements have been published yet.')}</section><details class="panel"><summary class="panel-heading">Recorder and process</summary><div class="panel-body">${detailsGrid([['Report source',data.report_source||'Profiler service'],['Report age',data.report_age_seconds==null?'Live':`${number(Math.round(data.report_age_seconds))} seconds`],['Continuous recording',data.status?(state.continuous_enabled?'Enabled':'Disabled'):'Unavailable'],['Completed captures',state.completed_chunks??0],['Retained data',`${((state.retained_bytes||0)/1048576).toFixed(1)} MiB`],['Retention',`${number(state.retention_seconds||0)} seconds`],['Process CPU time',`${Number(world.cpu_cumulative_seconds||0).toFixed(1)} s`],['Coverage gaps',state.gaps?.length??0]])}</div></details>`;}

function renderMapDetail(m){const b=m.bounds;return detailsGrid([['Map ID',m.id],['Name source',m.name_source],['Geometry',m.installed_geometry?'Installed':'Unavailable'],['Bounds',b?`${b.x_min}…${b.x_max}, ${b.y_min}…${b.y_max}`:'Unavailable'],['Monster groups',m.monster_groups_count??m.monster_groups?.length??0],['Resources',m.resources_count??m.resources?.length??0]])+`<section class="action-section" hidden id="map-teleport"><h3>Teleport to this map</h3><p class="muted">Choose a character and one of the validated walkable destinations.</p><label>Character<select id="map-character"><option value="">Loading characters…</option></select></label>${table([['Destination',text('label')],['Coordinates',r=>`${escapeHTML(r.x)}, ${escapeHTML(r.y)}, ${escapeHTML(r.z)}`],['',r=>`<button type="button" class="quiet" data-destination="${escapeHTML(JSON.stringify(r))}">Use destination</button>`]],m.destinations||[],'No validated destination is available for this map.')}</section><section class="action-section"><h3>Characters on this map</h3>${table(characterColumns(),(m.characters||[]).map(r=>({...r,map_id:m.id,map_name:m.name})),'No characters are currently saved on this map.')}</section><details class="action-section"><summary>Map content</summary>${table([['Transport',r=>escapeHTML(r.kind||r.type||'Transport')],['ID',text('id')],['Coordinates',r=>`${escapeHTML(r.x)}, ${escapeHTML(r.y)}`]],m.transports||[],'No transports indexed on this map.')}${table([['Resource',r=>escapeHTML(r.name||r.item_name||r.type||'Resource')],['Reference',r=>escapeHTML(r.resource_reference||r.reference||r.item_ref||r.id)],['Coordinates',r=>`${escapeHTML(r.x??'—')}, ${escapeHTML(r.y??'—')}`]],(m.resources||[]).slice(0,30),'No resources indexed on this map.')}</details>`;}
async function bindMapActions(m){
 const panel=$('#map-teleport');
 if(!panel||!m.destinations?.length)return;
 try{
  const data=await api('/characters?limit=100&offset=0');
  if(!panel.isConnected||data.world_actions_configured!==true)return;
  const online=(data.items||[]).filter(r=>r.online===true);
  if(!online.length)return;
  const select=panel.querySelector('#map-character');
  select.innerHTML='<option value="">Select a character</option>'+online.map(r=>`<option value="${escapeHTML(r.id)}">${escapeHTML(r.name)} · map ${escapeHTML(r.map_id)}</option>`).join('');
  panel.querySelectorAll('[data-destination]').forEach(button=>button.onclick=()=>{
   const id=select.value;
   if(!id){$('#editor-error').textContent='Select a character first.';return;}
   const destination=JSON.parse(button.dataset.destination);
   $('#editor').close();
   openCharacter(id,{...destination,map_id:m.id});
  });
  panel.hidden=false;
 }catch(error){if(panel.isConnected)$('#editor-error').textContent=error.message;}
}
let settingsCategory='';
async function renderSettings(version){
 const data=await allSettings();
 if(version!==renderVersion)return;
 const items=data.items||[];
 const categories=[...new Set(items.map(row=>row.category).filter(Boolean))].sort();
 $('#view').innerHTML=`
  <details class="panel" id="operations">
   <summary class="panel-heading">Service controls</summary>
   <div class="panel-body">
    <p class="muted">Restart a service only if the setting requires it. Restarting World disconnects players.</p>
    <div id="service-controls"></div>
    <p id="service-operation-status" class="action-status" role="status" hidden></p>
   </div>
  </details>
  ${searchbar('Setting name, category or value')}
  <div class="filter-row">
   <label>Category<select id="settings-category">
    <option value="">All categories</option>
    ${categories.map(category=>`<option value="${escapeHTML(category)}" ${category===settingsCategory?'selected':''}>${escapeHTML(category)}</option>`).join('')}
   </select></label>
   <span class="muted" id="settings-count" role="status"></span>
  </div>
  <section class="panel" id="settings-results"></section>`;
 const operations=$('#operations');
 let requested=false;
 operations.ontoggle=async()=>{
  if(!operations.open||requested)return;
  const output=$('#service-controls');
  requested=true;
  output.textContent='Checking services…';
  try{
   const data=await api('/operations/services');
   if(version!==renderVersion)return;
   output.innerHTML=renderServiceControls(data);
   bindServiceControls();
  }catch(error){
   requested=false;
   output.textContent=error.message;
  }
 };
 function filter(){
  const term=search.toLowerCase();
  const matches=items.filter(r=>(!settingsCategory||r.category===settingsCategory)&&
    (!term||[r.name,r.category,r.summary,JSON.stringify(r.preview)].join(' ').toLowerCase().includes(term)));
  $('#settings-count').textContent=number(matches.length)+' settings';
  $('#settings-results').innerHTML=table([
   ['Setting',r=>`<strong>${escapeHTML(r.name)}</strong><br><small class="muted">${escapeHTML(r.category)}</small>`],
   ['Current value',r=>`<span class="setting-preview">${escapeHTML(typeof r.preview==='object'?JSON.stringify(r.preview):r.preview)}</span>`],
   ['Takes effect',r=>escapeHTML(applyPolicy(r.apply_mode))],
   ['',r=>r.editable===false?'<span class="badge">Read only</span>':`<button type="button" class="quiet" data-setting="${escapeHTML(r.name)}">Edit</button>`]
  ],matches,'Try another search or category.');
  document.querySelectorAll('[data-setting]').forEach(b=>b.onclick=()=>openSetting(b.dataset.setting));
 }
 $('#settings-category').onchange=event=>{settingsCategory=event.target.value;filter();};
 bindLocalSearch(filter);
 filter();
}
function bindLocalSearch(filter){
 const form=$('#search-form');
 const input=form.elements.search;
 // The data is already local, so filtering needs no round trip.
 form.querySelector('button[type=submit]').remove();
 form.querySelector('#clear-search')?.remove();
 form.onsubmit=event=>event.preventDefault();
 input.oninput=()=>{search=input.value.trim();offset=0;filter();};
}
function applyPolicy(mode){return {new_actions:'Applies to new actions and cycles',live:'Applies immediately',immediate:'Applies immediately',reload:'Reload required',restart:'Service restart required',world_restart:'World restart required',next_login:'Applies at next login',next_load:'Applies on next load'}[mode]||String(mode||'See service policy').replaceAll('_',' ');}
async function openSetting(name){try{const row=await api('/settings/'+encodeURIComponent(name)),value=row.value;const complex=value!==null&&typeof value==='object';const bool=typeof value==='boolean';const numeric=typeof value==='number';$('#editor-title').textContent=name;$('#editor-error').textContent='';$('#editor-form button[type=submit]').hidden=false;$('#editor-form button[type=submit]').disabled=false;$('#cancel-editor').textContent='Cancel';$('#editor-fields').innerHTML=`<p class="muted">${escapeHTML(applyPolicy(row.apply_mode))}. ${escapeHTML(row.apply_reason||'Saving persists the setting. Use Service controls if a restart is required.')}</p>${row.validation?`<p class="field-note">${escapeHTML(row.validation)}</p>`:''}${row.edit_mode==='new_version'?field('new_version','New version',Number(value?.version||row.version||0)+1,{type:'number',min:Number(value?.version||row.version||0)+1,note:'Publishes a new immutable configuration version.'}):''}${row.edit_mode==='select_version'?field('selected_version','Published version',value?.version,{choices:(row.versions||[]).map(v=>[v.version,`${v.name} · version ${v.version}`])}):''}${detailsGrid([['Category',row.category],['Type',row.value_type||typeof value],['Revision',row.revision],['Size',`${number(row.bytes)} bytes`]])}`+(complex?`<label>JSON value<textarea id="setting-json" class="json-editor" spellcheck="false"></textarea></label><div class="inline-actions"><button type="button" id="format-setting">Format JSON</button><span class="muted">Objects and arrays must contain valid JSON.</span></div>`:bool?field('setting_value','Value',value,{type:'checkbox'}):field('setting_value','Value',value===null?'null':value,{type:numeric?'number':'textarea',wide:true}));if(row.edit_mode==='select_version')$('#field-selected_version').onchange=e=>{const selected=(row.versions||[]).find(v=>String(v.version)===e.target.value);if(selected&&$('#setting-json'))$('#setting-json').value=JSON.stringify({version:selected.version,key:selected.name},null,2);};if(complex){$('#setting-json').value=JSON.stringify(value,null,2);$('#format-setting').onclick=()=>{try{$('#setting-json').value=JSON.stringify(JSON.parse($('#setting-json').value),null,2);$('#editor-error').textContent='';}catch(error){$('#editor-error').textContent='Invalid JSON: '+error.message;}};}if(numeric)$('#field-setting_value').step='any';saveEditor=async form=>{let next;if(complex){try{next=JSON.parse($('#setting-json').value);}catch(error){throw Error('Invalid JSON: '+error.message);}if(next===null||typeof next!=='object'||Array.isArray(next)!==Array.isArray(value))throw Error('Keep the original '+(Array.isArray(value)?'array':'object')+' value type.');}else if(bool)next=form.elements.setting_value.checked;else if(numeric){if(!form.elements.setting_value.value.trim())throw Error('Enter a number.');next=Number(form.elements.setting_value.value);if(!Number.isFinite(next))throw Error('Enter a finite number.');}else if(value===null){try{next=JSON.parse(form.elements.setting_value.value);}catch{throw Error('Enter a valid JSON value.');}}else next=form.elements.setting_value.value;const result=await api('/settings/'+encodeURIComponent(name),{method:'PATCH',body:JSON.stringify({value:next,expected_revision:row.revision,...(row.edit_mode==='new_version'?{new_version:Number(form.elements.new_version.value)}:{})})});$('#editor').close();await load();notice((result.changed_name?'Published '+result.changed_name+'. ':'Setting saved. ')+applyPolicy(result.apply_mode||row.apply_mode)+'. '+(result.apply_reason||row.apply_reason||''));};showEditor();}catch(error){notice(error.message,true);}}
const serviceOperations=new Map();
function renderServiceControls(data){let rows=data.items||data.services||[];if(!Array.isArray(rows))rows=Object.entries(rows).map(([name,r])=>({name,...r}));return rows.map(r=>{const service=r.name||r.service||r.id;if(!['world','ecology','web','wakia','profiler'].includes(service))return '';return `<div class="service-control"><div><strong>${escapeHTML(r.label||service)}</strong><br>${status(r.ok??r.running??r.available,'Available','Unavailable')} <small class="muted">${escapeHTML(r.status||'')}</small></div><div><button type="button" data-service="${escapeHTML(service)}" ${r.restartable!==true?'disabled':''}>${serviceOperations.has(service)?'Check restart status':'Restart'}</button><span class="service-confirm" data-confirm="${escapeHTML(service)}" hidden> ${service==='world'?'Players will be disconnected. ':service==='web'?'The admin panel, shop and Adventures will be briefly unavailable. Refresh this page after the restart. ':''}Restart this service? <button type="button" class="danger" data-confirm-service="${escapeHTML(service)}">Confirm restart</button><button type="button" class="quiet" data-cancel-service="${escapeHTML(service)}">Cancel</button></span></div></div>`;}).join('')||'<p class="muted">No service controls are available.</p>';}
function bindServiceControls(){document.querySelectorAll('[data-service]').forEach(b=>b.onclick=()=>{if(serviceOperations.has(b.dataset.service)){restartService(b.dataset.service,b);return;}document.querySelectorAll('[data-confirm]').forEach(r=>r.hidden=r.dataset.confirm!==b.dataset.service);});document.querySelectorAll('[data-cancel-service]').forEach(b=>b.onclick=()=>b.closest('[data-confirm]').hidden=true);document.querySelectorAll('[data-confirm-service]').forEach(b=>b.onclick=()=>{const service=b.dataset.confirmService;b.closest('[data-confirm]').hidden=true;restartService(service,document.querySelector(`[data-service="${service}"]`));});}
async function restartService(service,button){const output=$('#service-operation-status');let operation=serviceOperations.get(service);if(!operation){operation={request_id:crypto.randomUUID()};serviceOperations.set(service,operation);}button.disabled=true;output.hidden=false;output.textContent='Submitting service restart…';let terminal=false;try{let receipt=operation.handle?await api('/operations/'+encodeURIComponent(operation.handle)):await api('/operations/restart',{method:'POST',body:JSON.stringify({service,request_id:operation.request_id})});operation.handle=receipt.handle||receipt.id||operation.handle;for(let tries=0;tries<60;tries++){if(receipt.status==='completed'){terminal=true;serviceOperations.delete(service);output.textContent=service+' restart completed. '+(receipt.result?.message||'');return;}if(['failed','cancelled'].includes(receipt.status)){terminal=true;serviceOperations.delete(service);throw Error(receipt.error||'Restart failed.');}output.textContent=service+' restart '+(receipt.status||'pending')+(receipt.phase?' ('+receipt.phase.replaceAll('_',' ')+')':'')+'. Waiting for confirmation…';if(!operation.handle)throw Error('Missing operation receipt.');await new Promise(resolve=>setTimeout(resolve,1000));receipt=await api('/operations/'+encodeURIComponent(operation.handle));}output.textContent='Restart still pending. Receipt: '+operation.handle+'. Check restart status to continue.';}catch(error){output.textContent=error.message+(terminal?'':operation.handle?' Check restart status to resume.':' Retry will reuse the same request identifier.');}finally{button.disabled=false;button.textContent=terminal?'Restart':operation.handle?'Check restart status':'Retry same restart';}}

async function allSettings(){const items=[];let offset=0;while(true){const data=await api('/settings?limit=100&offset='+offset);items.push(...(data.items||[]));offset+=data.items?.length||0;if(offset>=data.total||!data.items?.length)break;}return {items,total:items.length};}

let objectiveTab='all';
async function renderObjectives(version){
 const data=await api('/objectives/definitions');if(version!==renderVersion)return;
 $('#page-actions').innerHTML='<button class="primary" id="create-objective">Create objective</button>';
 $('#create-objective').onclick=()=>openObjective(null);
 $('#view').innerHTML=objectiveTabs()+`<details class="panel"><summary class="panel-heading">Character diagnostics</summary><div class="panel-body"><form id="objective-inspect" class="searchbar"><label>Character ID<input name="character" type="number" min="1" required></label><button type="submit">Inspect progress and delivery</button></form><div id="objective-diagnostics"><p class="muted">Inspect progress, received events, and pending or delivered rewards.</p></div></div></details>
   ${searchbar('Title, key or event')}
   <section class="panel" id="objective-results"></section>`;
 const allRows=(data.items||[]).filter(({definition})=>{
  if(objectiveTab==='all')return true;
  if(['weekly','daily'].includes(objectiveTab))return definition?.schedule?.type===objectiveTab;
  return definition?.kind===objectiveTab;
 });
 function filter(){
  const term=search.toLowerCase();
  const matches=term?allRows.filter(r=>[r.definition?.title,r.key,...(r.definition?.objectives||[]).map(o=>o.event)]
    .join(' ').toLowerCase().includes(term)):allRows;
  if(offset>=matches.length)offset=0;
  const rows=matches.slice(offset,offset+30);
  $('#objective-results').innerHTML=table([
   ['Definition',r=>`<strong>${escapeHTML(r.definition?.title||r.key)}</strong><br><small class="muted">${escapeHTML(r.key)}</small>`],
   ['Kind',r=>escapeHTML(r.definition?.kind)],
   ['Events',r=>escapeHTML((r.definition?.objectives||[]).map(o=>o.event).join(', '))],
   ['Schedule',r=>escapeHTML(r.definition?.schedule?.type)],
   ['Status',r=>status(r.definition?.enabled)],
   ['',r=>`<button type="button" class="quiet" data-objective="${escapeHTML(r.key)}">Edit</button>`]
  ],rows,search?'Try another title, key or event.':'No objectives in this section.')+pager({total:matches.length,items:rows});
  document.querySelectorAll('[data-objective]').forEach(button=>button.onclick=()=>openObjective(rows.find(r=>r.key===button.dataset.objective)));
  document.querySelectorAll('[data-offset]').forEach(button=>button.onclick=()=>{
   offset=Number(button.dataset.offset);
   filter();
   $('#search-form input').focus();
  });
 }
 bindLocalSearch(filter);
 bindObjectiveTabs();
 filter();
 $('#objective-inspect').onsubmit=async e=>{e.preventDefault();const id=Number(new FormData(e.target).get('character'));const output=$('#objective-diagnostics');output.textContent='Loading…';try{const results=await Promise.all(['progress','events','rewards'].map(async name=>({name,data:await api(`/objectives/${name}?character_id=${id}&limit=100`)})));output.innerHTML=results.map(result=>`<h3>${escapeHTML(result.name)}</h3>${table([['Record',r=>`<pre class="audit-data">${escapeHTML(JSON.stringify(r,null,2))}</pre>${result.name==='events' && Number(r.attempts)>=5 && !r.processed_at?`<button type="button" data-retry-event="${escapeHTML(r.id)}">Retry quarantined event</button>`:''}`]],result.data.items||[],'No records for this character.')}`).join('');output.querySelectorAll('[data-retry-event]').forEach(button=>button.onclick=async()=>{button.disabled=true;try{await api('/objectives/events/'+encodeURIComponent(button.dataset.retryEvent)+'/retry',{method:'POST',body:JSON.stringify({})});button.textContent='Retry queued. Inspect again to refresh.';}catch(error){notice(error.message,true);button.disabled=false;}});}catch(error){output.textContent=error.message;}};
}
function objectiveRule(rule={}){return `<div class="objective-rule field-grid">${field('rule_key','Objective key',rule.key||'objective',{required:true})}<label>Server event<input name="rule_event" list="objective-event-options" value="${escapeHTML(rule.event||'original_monster_killed')}" required><span class="field-note">Choose a published event or enter a custom server event.</span></label>${field('rule_target','Required count',rule.target||20,{type:'number',min:1,required:true})}${field('rule_filters','Event filters (JSON)',JSON.stringify(rule.filters||{},null,2),{type:'textarea',note:'Match fields by value or allowed-value list. Map/zone/dungeon achievements use explicit map_id, zone_id, or dungeon_definition_id bindings. PvP eligibility can require won: true, same_account: false, reason: "defeat"; not every duel qualifies.'})}<button type="button" class="quiet remove-rule">Remove objective</button></div>`;}
function objectiveReward(reward={kind:'kamas',amount:1000}){const kind=reward.kind||({2:'title',3:'emote',5:'item',6:'xp'}[reward.aeV]||'kamas');return `<div class="objective-reward field-grid">${field('reward_kind','Reward type',kind,{choices:[['kamas','Kamas'],['item','Item'],['random_item','Random item'],['title','Title'],['emote','Emote'],['xp','Character experience'],['scaled','Level-scaled policy']]})}${field('reward_amount','Kamas / experience / item quantity',reward.amount||reward.quantity||(kind==='xp'?reward.ckl?.[0]:reward.ckl?.[1])||1,{type:'number',min:1,required:true,note:'Title and emote rewards ignore this amount.'})}${field('reward_policy','Reward policy key',reward.policy_key||'',{note:'Used only for level-scaled rewards.'})}${field('reward_refs','Item / title / emote reference(s)',kind==='xp'?'':reward.ckl?.[0]||reward.references?.join(', ')||'',{note:'One reference for an item, title, or emote; comma-separated pool for random equipment. Experience needs no reference.'})}<button type="button" class="quiet remove-reward">Remove reward</button></div>`;}
function showField(parent,name,enabled){
 const control=parent.querySelector(`[name="${name}"]`);
 control.disabled=!enabled;
 control.closest('label').hidden=!enabled;
}
function bindObjectiveRows(){
 document.querySelectorAll('.objective-reward').forEach(row=>{
  const type=row.querySelector('[name="reward_kind"]');
  const update=()=>{
   showField(row,'reward_amount',['kamas','xp','item','random_item'].includes(type.value));
   showField(row,'reward_refs',['title','emote','item','random_item'].includes(type.value));
   showField(row,'reward_policy',type.value==='scaled');
  };
  type.onchange=update;
  update();
 });
 document.querySelectorAll('[name="reward_policy"]').forEach(input=>input.setAttribute('list','reward-policy-options'));document.querySelectorAll('.remove-rule,.remove-reward').forEach(b=>b.onclick=()=>b.parentElement.remove());}
async function openObjective(row){
 let rewardPolicies=[];try{rewardPolicies=(await api('/objectives/reward-policies')).items||[];}catch(error){notice(error.message,true);return;}
 const definition=row?.definition||{kind:objectiveTab==='achievement'?'achievement':objectiveTab==='pvp'?'pvp':objectiveTab==='daily'?'daily':objectiveTab==='weekly'?'recurring':'task',schedule:{type:['daily','weekly'].includes(objectiveTab)?objectiveTab:'once',timezone:'UTC'}},schedule=definition.schedule||{type:'once',timezone:'UTC'};
 $('#editor-title').textContent=row?'Edit objective: '+row.key:'Create objective';$('#editor-error').textContent='';$('#editor-form button[type=submit]').hidden=false;$('#editor-form button[type=submit]').disabled=false;$('#cancel-editor').textContent='Cancel';
 const kinds=['task','achievement','mission','daily','recurring','almanax','pvp'];
 $('#editor-fields').innerHTML=`<div class="field-grid">${field('objective_key','Unique key',row?.key||'',{required:true,note:'Stable identifier; use letters, digits, underscores, dots, colons, or hyphens.'})}${field('objective_title','Title',definition.title||'',{required:true})}${field('objective_min_level','Minimum player level',definition.level_range?.minimum||1,{type:'number',min:1,max:200,required:true})}${field('objective_max_level','Maximum player level',definition.level_range?.maximum||200,{type:'number',min:1,max:200,required:true})}${field('objective_kind','Category',definition.kind||'task',{choices:kinds.map(k=>[k,k])})}${field('objective_enabled','Enabled',definition.enabled??true,{type:'checkbox'})}${field('objective_description','Description',definition.description||'',{type:'textarea',wide:true})}${field('objective_prerequisites','Prerequisite keys',(definition.prerequisite_keys||[]).join(', '),{wide:true,note:'Optional comma-separated objective keys.'})}</div><section class="action-section"><h3>Schedule</h3><div class="field-grid">${field('schedule_type','Recurrence',schedule.type,{choices:['once','daily','weekly','interval','calendar'].map(k=>[k,k])})}${field('schedule_timezone','Time zone',schedule.timezone||'UTC',{required:true,note:'IANA zone, for example America/Bogota.'})}${field('schedule_seconds','Interval seconds',schedule.seconds||86400,{type:'number',min:60,max:31536000})}${field('schedule_anchor','Interval anchor',schedule.anchor||new Date().toISOString(),{note:'ISO timestamp including time zone.'})}${field('schedule_dates','Calendar dates',(schedule.dates||[]).join(', '),{note:'YYYY-MM-DD, comma-separated.'})}${field('schedule_month_days','Annual calendar dates',(schedule.month_days||[]).join(', '),{note:'MM-DD, comma-separated; useful for Almanax.'})}</div></section><section class="action-section"><h3>Required objectives</h3><p class="muted">Every objective is required and may progress in any order.</p><datalist id="objective-event-options"><option value="original_monster_killed"></option><option value="monster_seed_planted"></option><option value="combat_completed"></option><option value="account_character_level_progressed"></option><option value="account_profession_level_progressed"></option><option value="dungeon_completed"></option><option value="achievement_completed"></option><option value="pvp_completed"></option><option value="map_visited"></option><option value="zone_entered"></option><option value="weekly_challenge_completed"></option></datalist><div id="objective-rules">${(definition.objectives||[{key:'step',event:'original_monster_killed',target:20,filters:{}}]).map(objectiveRule).join('')}</div><button type="button" id="add-objective-rule">Add objective</button></section><section class="action-section"><h3>Rewards</h3><div id="objective-rewards">${(definition.rewards||[]).map(objectiveReward).join('')}</div><button type="button" id="add-objective-reward">Add reward</button><p class="muted">All objectives must finish before rewards are delivered, in any order. Each recurrence has its own progress and delivery record.</p></section>`;
 $('#editor-fields').insertAdjacentHTML('beforeend','<datalist id="reward-policy-options">'+rewardPolicies.map(policy=>`<option value="${escapeHTML(policy.key)}"></option>`).join('')+'</datalist>');
 $('#field-objective_key').readOnly=Boolean(row);
 const recurrence=$('#field-schedule_type');
 const showSchedule=()=>{
  for(const field of ['schedule_seconds','schedule_anchor'])showField($('#editor-fields'),field,recurrence.value==='interval');
  for(const field of ['schedule_dates','schedule_month_days'])showField($('#editor-fields'),field,recurrence.value==='calendar');
 };
 recurrence.onchange=showSchedule;
 showSchedule();
 $('#add-objective-rule').onclick=()=>{$('#objective-rules').insertAdjacentHTML('beforeend',objectiveRule({key:'step_'+($('#objective-rules').children.length+1)}));bindObjectiveRows();};
 $('#add-objective-reward').onclick=()=>{$('#objective-rewards').insertAdjacentHTML('beforeend',objectiveReward());bindObjectiveRows();};bindObjectiveRows();
 saveEditor=async form=>{
  const val=name=>form.elements[name].value.trim(),split=value=>value.split(',').map(s=>s.trim()).filter(Boolean);
  const type=val('schedule_type'),nextSchedule={type,timezone:val('schedule_timezone')};
  if(type==='interval'){nextSchedule.seconds=Number(val('schedule_seconds'));nextSchedule.anchor=val('schedule_anchor');}
  if(type==='calendar'){nextSchedule.dates=split(val('schedule_dates'));nextSchedule.month_days=split(val('schedule_month_days'));}
  const objectives=[...document.querySelectorAll('.objective-rule')].map(el=>{const get=name=>el.querySelector(`[name="${name}"]`).value.trim();let filters;try{filters=JSON.parse(get('rule_filters'));}catch{throw new Error('Each objective needs valid JSON event filters.');}return {key:get('rule_key'),event:get('rule_event'),target:Number(get('rule_target')),filters};});
  const rewards=readObjectiveRewards(document);
  const key=val('objective_key');if(!/^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}$/.test(key))throw new Error('Use a letter or digit first, then letters, digits, underscores, dots, colons, or hyphens (maximum 128 characters).');
  const next={...definition,key,title:val('objective_title'),description:val('objective_description'),kind:val('objective_kind'),level_range:{minimum:Number(val('objective_min_level')),maximum:Number(val('objective_max_level'))},enabled:form.elements.objective_enabled.checked,prerequisite_keys:split(val('objective_prerequisites')),schedule:nextSchedule,objectives,rewards};
  if(!definition.level_range && next.level_range.minimum===1 && next.level_range.maximum===200)delete next.level_range;
  await api('/objectives/definitions/'+encodeURIComponent(key),{method:'PUT',body:JSON.stringify({definition:next,expected_revision:row?.revision||0})});$('#editor').close();await load();notice('Objective saved. New progress follows the configured schedule.');
 };showEditor();
}

function readObjectiveRewards(root){const split=value=>value.split(',').map(s=>s.trim()).filter(Boolean);return [...root.querySelectorAll('.objective-reward')].map(el=>{const get=name=>el.querySelector(`[name="${name}"]`).value;const kind=get('reward_kind'),amount=Number(get('reward_amount')),refs=split(get('reward_refs')).map(Number);if(kind==='scaled')return {kind,policy_key:get('reward_policy').trim()};if(kind==='kamas')return {kind,amount};if(kind==='xp')return {aeV:6,ckl:[amount]};if(!refs.length||refs.some(ref=>!Number.isInteger(ref)||ref<1))throw new Error('Rewards need positive integer references.');if(kind==='title'||kind==='emote'){if(refs.length!==1)throw new Error('Title and emote rewards need exactly one reference.');return {aeV:kind==='title'?2:3,ckl:[refs[0]]};}if(kind==='item'){if(refs.length!==1)throw new Error('An item reward needs exactly one reference.');return {aeV:5,ckl:[refs[0],amount]};}return {kind,references:refs,quantity:amount};});}
function objectiveTabs(){return `<div class="objective-tabs" role="navigation" aria-label="Objective sections">${[['all','All objectives'],['achievement','Achievements'],['pvp','PvP'],['daily','Daily'],['weekly','Weekly'],['ranking','Weekly ranking'],['policies','Reward policies'],['profiles','Challenge profiles']].map(([key,label])=>`<button type="button" class="${objectiveTab===key?'primary':'quiet'}" data-objective-tab="${key}" aria-pressed="${objectiveTab===key}">${label}</button>`).join('')}</div>`;}
function bindObjectiveTabs(){document.querySelectorAll('[data-objective-tab]').forEach(b=>b.onclick=()=>{objectiveTab=b.dataset.objectiveTab;search='';offset=0;load();});}
function configureObjectiveEditor(title,html){$('#editor-title').textContent=title;$('#editor-fields').innerHTML=html;$('#editor-error').textContent='';$('#editor-form button[type=submit]').hidden=false;$('#editor-form button[type=submit]').disabled=false;$('#cancel-editor').textContent='Cancel';}
async function renderRewardPolicies(version){const data=await api('/objectives/reward-policies');if(version!==renderVersion)return;$('#page-actions').innerHTML='<button class="primary" id="create-policy">Create reward policy</button>';$('#create-policy').onclick=()=>openRewardPolicy(null);$('#view').innerHTML=objectiveTabs()+`<section class="panel"><div class="panel-heading"><h2>Level-scaled rewards</h2></div><div class="panel-body"><p>Policies cover player levels 1–200 using contiguous bands. Equipment pools are checked against native item authority and the player’s frozen source level. Add materials as item rewards, using their item references.</p></div>${table([['Key',text('key')],['Level bands',r=>number(r.policy?.bands?.length)],['Revision',r=>number(r.revision)],['',r=>`<button data-policy="${escapeHTML(r.key)}">Edit</button>`]],data.items||[])}</section>`;bindObjectiveTabs();document.querySelectorAll('[data-policy]').forEach(b=>b.onclick=()=>openRewardPolicy(data.items.find(r=>r.key===b.dataset.policy)));}
function rewardBand(band={minimum:1,maximum:200,rewards:[{kind:'kamas',amount:1000}]}){return `<section class="reward-band action-section"><div class="field-grid">${field('band_minimum','Minimum level',band.minimum,{type:'number',min:1,max:200,required:true})}${field('band_maximum','Maximum level',band.maximum,{type:'number',min:1,max:200,required:true})}</div><div class="band-rewards">${band.rewards.map(objectiveReward).join('')}</div><button type="button" class="add-band-reward">Add reward to band</button> <button type="button" class="quiet remove-band">Remove band</button></section>`;}
function bindRewardBands(){bindObjectiveRows();document.querySelectorAll('.reward-band').forEach(band=>{band.querySelector('.add-band-reward').onclick=()=>{band.querySelector('.band-rewards').insertAdjacentHTML('beforeend',objectiveReward());bindRewardBands();};band.querySelector('.remove-band').onclick=()=>band.remove();band.querySelectorAll('[name="reward_kind"] option[value="scaled"]').forEach(option=>option.remove());});}
function openRewardPolicy(row){configureObjectiveEditor(row?'Edit reward policy':'Create reward policy',field('policy_key','Policy key',row?.key||'',{required:true})+'<p class="muted">Bands must cover levels 1–200 without gaps or overlaps. Use item references for crafting materials or equipment.</p><div id="reward-policy-bands">'+(row?.policy?.bands||[{minimum:1,maximum:200,rewards:[{kind:'kamas',amount:1000}]}]).map(rewardBand).join('')+'</div><button type="button" id="add-reward-band">Add level band</button>');$('#field-policy_key').readOnly=Boolean(row);$('#add-reward-band').onclick=()=>{$('#reward-policy-bands').insertAdjacentHTML('beforeend',rewardBand());bindRewardBands();};bindRewardBands();saveEditor=async form=>{const key=form.elements.policy_key.value.trim();const bands=[...document.querySelectorAll('.reward-band')].map(band=>({minimum:Number(band.querySelector('[name="band_minimum"]').value),maximum:Number(band.querySelector('[name="band_maximum"]').value),rewards:readObjectiveRewards(band)}));await api('/objectives/reward-policies/'+encodeURIComponent(key),{method:'PUT',body:JSON.stringify({policy:{bands},expected_revision:row?.revision||0})});$('#editor').close();await load();notice('Reward policy saved.');};showEditor();}
async function renderObjectiveRanking(version){$('#page-actions').innerHTML='';$('#view').innerHTML=objectiveTabs()+`<section class="panel"><div class="panel-heading"><h2>Weekly ranking</h2></div><div class="panel-body"><form id="ranking-query" class="searchbar"><label>Week (Monday, UTC)<input name="week" type="date" required></label><label>Level bracket<input name="bracket" placeholder="All brackets, or an exact bracket key"></label><button type="submit">Load ranking</button></form><p class="muted">Shows account results for the selected week and bracket, using the authoritative server ranking.</p><div id="ranking-results"></div></div></section>`;bindObjectiveTabs();const monday=new Date();monday.setUTCDate(monday.getUTCDate()-(monday.getUTCDay()+6)%7);$('#ranking-query').elements.week.value=monday.toISOString().slice(0,10);$('#ranking-query').onsubmit=async e=>{e.preventDefault();const params=new URLSearchParams(new FormData(e.target));params.set('limit','100');if(!params.get('bracket')?.trim())params.delete('bracket');const output=$('#ranking-results');output.textContent='Loading…';try{const data=await api('/objectives/rankings?'+params);if(version!==renderVersion)return;output.innerHTML=table([['Bracket',text('bracket')],['Rank',text('rank')],['Account',text('account_id')],['Character',text('character_id')],['Level',text('level')],['Points',text('points')],['Completed',r=>escapeHTML(date(r.completed_at))]],data.items||[]);}catch(error){output.textContent=error.message;}};}
async function renderChallengeProfiles(version){const data=await api('/objectives/challenge-profiles');if(version!==renderVersion)return;$('#page-actions').innerHTML='<button class="primary" id="create-challenge-profile">Create profile</button>';$('#create-challenge-profile').onclick=()=>openChallengeProfile(null);$('#view').innerHTML=objectiveTabs()+`<section class="panel"><div class="panel-heading"><h2>Weekly challenge encounters</h2></div>${table([['Profile',r=>escapeHTML(r.definition?.title||r.key)],['Levels',r=>`${escapeHTML(r.definition?.min_level)}–${escapeHTML(r.definition?.max_level)}`],['Map',r=>escapeHTML(r.definition?.map_id)],['Status',r=>status(r.definition?.enabled)],['Revision',text('revision')],['',r=>`<button data-profile="${escapeHTML(r.key)}">Edit</button>`]],data.items||[])}</section>`;bindObjectiveTabs();document.querySelectorAll('[data-profile]').forEach(b=>b.onclick=()=>openChallengeProfile(data.items.find(r=>r.key===b.dataset.profile)));}
function challengeRosterMember(member={ref_id:1,level:10,count:1}){return `<div class="challenge-member field-grid">${field('roster_ref','Monster reference',member.ref_id,{type:'number',min:1,required:true})}${field('roster_level','Native monster level',member.level,{type:'number',min:1,required:true})}${field('roster_count','Count',member.count,{type:'number',min:1,max:12,required:true})}<button class="quiet remove-member" type="button">Remove monster</button></div>`;}
function openChallengeProfile(row){const value=row?.definition||{};configureObjectiveEditor(row?'Edit challenge profile':'Create challenge profile',`<div class="field-grid">${field('profile_key','Key',row?.key||'',{required:true})}${field('profile_title','Title',value.title||'',{required:true})}${field('profile_enabled','Enabled',value.enabled??true,{type:'checkbox'})}${field('profile_min','Minimum player level',value.min_level||1,{type:'number',min:1,max:200,required:true})}${field('profile_max','Maximum player level',value.max_level||20,{type:'number',min:1,max:200,required:true})}${field('profile_map','Native map ID',value.map_id||'',{type:'number',min:1,required:true})}${field('profile_x','Anchor X',value.anchor?.[0]??0,{type:'number',required:true})}${field('profile_y','Anchor Y',value.anchor?.[1]??0,{type:'number',required:true})}${field('profile_z','Anchor Z',value.anchor?.[2]??0,{type:'number',required:true})}${field('profile_route','Source route key',value.source_route_key||'',{required:true})}</div><section class="action-section"><h3>Encounter roster</h3><p class="muted">Up to 12 monsters, each using an enabled native reference and its permitted native level.</p><div id="challenge-roster">${(value.roster||[{ref_id:1,level:10,count:1}]).map(challengeRosterMember).join('')}</div><button type="button" id="add-challenge-member">Add monster</button></section>`);$('#field-profile_key').readOnly=Boolean(row);const bind=()=>document.querySelectorAll('.remove-member').forEach(b=>b.onclick=()=>b.parentElement.remove());$('#add-challenge-member').onclick=()=>{$('#challenge-roster').insertAdjacentHTML('beforeend',challengeRosterMember());bind();};bind();saveEditor=async form=>{const get=name=>form.elements[name].value.trim(),key=get('profile_key');const definition={key,title:get('profile_title'),enabled:form.elements.profile_enabled.checked,min_level:Number(get('profile_min')),max_level:Number(get('profile_max')),map_id:Number(get('profile_map')),anchor:['x','y','z'].map(axis=>Number(get('profile_'+axis))),source_route_key:get('profile_route'),roster:[...document.querySelectorAll('.challenge-member')].map(el=>({ref_id:Number(el.querySelector('[name="roster_ref"]').value),level:Number(el.querySelector('[name="roster_level"]').value),count:Number(el.querySelector('[name="roster_count"]').value)}))};await api('/objectives/challenge-profiles/'+encodeURIComponent(key),{method:'PUT',body:JSON.stringify({definition,expected_revision:row?.revision||0})});$('#editor').close();await load();notice('Challenge profile saved.');};showEditor();}

verifySession();
