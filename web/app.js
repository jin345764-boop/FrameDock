'use strict';
const $ = id => document.getElementById(id);
const escapeHTML = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const token = new URLSearchParams(location.hash.slice(1)).get('token') || sessionStorage.getItem('framedock-token') || '';
if (token) sessionStorage.setItem('framedock-token', token);
history.replaceState(null, '', '/');
const activeStates = ['resolving', 'downloading', 'processing'];
const stateNames = {queued:'等待下载',resolving:'解析中',downloading:'下载中',processing:'合并 / 转码',paused:'已暂停',cancelled:'已取消',failed:'下载失败',completed:'已完成'};
let state = null, initialized = false, currentView = 'queue', currentFilter = 'all', detailId = null, lastRows = '', toastTimer, pollTimer;

async function api(path, data, timeout = 30000) {
  const response = await fetch('/api/' + path, {method:data === undefined ? 'GET':'POST', headers:{'X-FrameDock-Token':token, ...(data === undefined ? {} : {'Content-Type':'application/json'})}, body:data === undefined ? undefined : JSON.stringify(data), signal:AbortSignal.timeout(timeout)});
  const body = await response.json();
  if (!response.ok) throw new Error(body.error || '操作失败，请重试。');
  return body;
}
function toast(text, duration = 5500) {
  clearTimeout(toastTimer); $('toast').textContent = text; $('toast').hidden = false;
  toastTimer = setTimeout(() => $('toast').hidden = true, duration);
}
async function run(button, work) {
  if(button) button.disabled = true;
  try { await work(); await refresh(); } catch (error) {toast(error.message || '无法连接下载服务。');}
  finally {if(button) button.disabled = false;}
}
function options() {
  return {folder:$('folder').value.trim(), mode:$('mode').value, quality:Number($('quality').value), playlist:$('playlist').checked,
    concurrency:Number($('concurrency').value), proxy:$('proxy').value.trim(), cookies:$('cookies').value.trim()};
}
function setOptions(settings) {
  ['folder','mode','quality','concurrency','proxy','cookies'].forEach(id => $(id).value = settings[id] ?? '');
  $('playlist').checked = settings.playlist; updateMode();
}
function updateMode() { $('quality').disabled = $('mode').value === 'mp3'; }
function switchView(view) {
  currentView = view;
  document.querySelectorAll('[data-view]').forEach(button => button.classList.toggle('active', button.dataset.view === view));
  ['queue','settings','help'].forEach(name => $('view-' + name).hidden = name !== view);
  $('queue-section').hidden = !['queue','completed'].includes(view);
  const text = {queue:['视频下载工作台','把参考片，收入你的素材库。'],completed:['已完成的视频','收好灵感，随时回看。'],settings:['下载设置','按你的工作习惯，安排每一次下载。'],help:['使用说明','从一条链接，到一份本地素材。']}[view];
  $('page-title').textContent = text[0];
  const dot = document.createElement('span'); dot.className = 'header-dot'; dot.textContent = '.'; $('page-title').append(dot);
  $('page-subtitle').textContent = text[1];
  $('queue-title').textContent = view === 'completed' ? '已完成记录' : '下载队列';
  $('start-all').hidden = $('pause-all').hidden = $('retry-all').hidden = view === 'completed';
  document.querySelector('.filter-bar').hidden = view === 'completed';
  render();
}
function renderEngine() {
  const engine = state.engine;
  $('engine-banner').hidden = engine.ready && !engine.error && !engine.warning;
  $('engine-title').textContent = engine.busy ? '正在配置下载组件' : engine.error ? '组件配置需要继续' : engine.warning ? '基础组件已就绪，YouTube 支持待配置' : '等待下载组件';
  $('engine-message').textContent = [engine.error || engine.message, engine.warning].filter(Boolean).join('\n');
  $('engine-progress').value = engine.progress || 0;
  $('engine-progress').hidden = !engine.busy;
  $('engine-retry').hidden = engine.busy;
  $('engine-cancel').hidden = !engine.busy;
  const labels = {'yt-dlp':'视频解析 / 下载',ffmpeg:'合并 / 转码',ffprobe:'编码检测',deno:'YouTube 运行支持'};
  $('components').innerHTML = Object.entries(labels).map(([name,label]) => `<div class="component"><strong>${name}</strong><span class="${engine.components[name]?'ready':''}">${engine.components[name]?'● 已就绪':'○ 待配置'} · ${label}</span></div>`).join('');
  $('update-engine').disabled = $('install-engine').disabled = Boolean(engine.busy);
  $('import-components').disabled = Boolean(engine.busy);
}
function render() {
  if(!state) return;
  const jobs = state.jobs;
  const count = kind => jobs.filter(j => j.state === kind).length;
  const active = jobs.filter(j => activeStates.includes(j.state)).length;
  $('metric-all').textContent = String(jobs.length).padStart(2,'0');
  $('metric-active').textContent = String(active).padStart(2,'0');
  $('metric-completed').textContent = String(count('completed')).padStart(2,'0');
  $('metric-failed').textContent = String(count('failed')).padStart(2,'0');
  $('nav-count').textContent = jobs.filter(j => j.state !== 'completed' && j.state !== 'cancelled').length;
  const search = $('search').value.toLowerCase();
  const visible = jobs.filter(job => {
    if(currentView === 'completed') return job.state === 'completed';
    if(search && ![job.title,job.url,job.platform].join(' ').toLowerCase().includes(search)) return false;
    return currentFilter === 'all' || (currentFilter === 'active' ? activeStates.includes(job.state) || job.state === 'queued' : job.state === currentFilter);
  }).sort((a,b) => b.created-a.created);
  $('queue-total').textContent = visible.length + ' 项';
  $('empty').hidden = visible.length > 0;
  $('empty').querySelector('h3').textContent = jobs.length ? (currentView === 'completed' ? '完成的视频会出现在这里' : '当前筛选下没有任务') : '下一支好片，从一个链接开始';
  $('empty').querySelector('p').textContent = jobs.length ? '你可以回到下载队列，继续或重试其他任务。' : '粘贴视频链接，支持 YouTube、Behance、Vimeo、Pinterest、Facebook、Instagram 和哔哩哔哩。';
  const rows = visible.map(job => {
    const e = escapeHTML;
    const quality = job.options.mode === 'mp3' ? '仅音频' : job.options.quality ? job.options.quality+'p 上限' : '最高可用';
    let status = stateNames[job.state] || job.state;
    if(job.state === 'queued' && !state.engine.ready) status = '等待组件';
    const platformStyle = {YouTube:'yt',Behance:'be',Vimeo:'vi',Pinterest:'pi',Facebook:'fb',Instagram:'ig','哔哩哔哩':'bili'}[job.platform] || 'vi';
    const symbol = {YouTube:'▶',Vimeo:'v',Behance:'Bē',Pinterest:'P',Facebook:'f',Instagram:'ig','哔哩哔哩':'哔'}[job.platform] || '▶';
    let actions = `<button class="text-button" data-action="detail">详情</button>`;
    if(activeStates.includes(job.state) || job.state === 'queued') actions = `<button class="text-button" data-action="pause">暂停</button>`+actions+`<button class="text-button danger" data-action="cancel">取消</button>`;
    else if(job.state === 'paused') actions = `<button class="text-button" data-action="start">继续</button>`+actions+`<button class="text-button danger" data-action="remove">移除</button>`;
    else if(job.state === 'failed' || job.state === 'cancelled') actions = `<button class="text-button" data-action="retry">重试</button>`+actions+`<button class="text-button danger" data-action="remove">移除</button>`;
    else actions = `<button class="text-button" data-action="open">${job.items>1||job.files.length>1?'打开目录':'打开'}</button>`+actions+`<button class="text-button danger" data-action="remove">移除</button>`;
    const percent = Number(job.progress || 0);
    return `<tr data-id="${e(job.id)}"><td><div class="video-cell"><div class="video-icon ${platformStyle}">${symbol}</div><div class="video-text"><span class="video-title" title="${e(job.title)}">${e(job.title)}</span><a class="source-link" href="${e(job.url)}" target="_blank" rel="noreferrer">${e(job.platform)} · ${e(job.url)}</a>${job.items>1?`<span class="quality-label">已保存 ${job.files.length} 个文件</span>`:''}${job.error?`<span class="row-error" title="${e(job.error)}">${e(job.error)}</span>`:''}</div></div></td><td><span class="format-badge">${{mp4:'MP4 / H.264',original:'源编码',mp3:'MP3'}[job.options.mode]}</span><span class="quality-label">${quality}</span></td><td><progress max="100" value="${percent.toFixed(1)}" aria-label="下载进度"></progress><div class="progress-text"><span>${percent.toFixed(0)}%${job.items>1?' · '+job.item+'/'+job.items:''}</span><span>${e(job.speed || job.eta || '')}</span></div></td><td><span class="state ${e(job.state)}">${status}</span></td><td><div class="actions">${actions}</div></td></tr>`;
  }).join('');
  if(rows !== lastRows){$('jobs').innerHTML=rows;lastRows=rows;}
  $('queue-summary').textContent = active ? `${active} 个任务处理中 · ${count('queued')} 个等待` : count('queued') ? `${count('queued')} 个任务等待启动` : jobs.length ? `${count('completed')} 个任务已完成 · ${count('paused')} 个已暂停` : '队列已就绪';
  renderEngine();
  if(detailId && $('detail-dialog').open) renderDetail();
}
function renderDetail() {
  const job = state.jobs.find(j => j.id === detailId); if(!job) return;
  $('detail-title').textContent = job.title;
  const e = escapeHTML;
  $('detail-info').innerHTML = `<div>${e(job.platform)} · ${e(stateNames[job.state])} · ${job.files.length} 个文件</div><div>${e(job.url)}</div><div>保存目录：${e(job.options.folder)}</div>${job.files.map(file=>`<div>文件：${e(file)}</div>`).join('')}${job.error?`<div class="error">${e(job.error)}</div>`:''}`;
  const log = $('detail-log'); const bottom = log.scrollTop + log.clientHeight >= log.scrollHeight-30;
  log.textContent = job.logs.join('\n') || '任务尚未产生下载日志。';
  if(bottom) log.scrollTop = log.scrollHeight;
}
async function refresh() {
  try {
    state = await api('state');
    if(!initialized){setOptions(state.settings);initialized=true;}
    $('connection').textContent = '● 本地服务已连接';render();
  } catch(error) { $('connection').textContent='○ 本地服务未连接'; if(!initialized) toast(error.message,10000); }
}
async function poll() {await refresh();pollTimer=setTimeout(poll,1400);}

document.querySelectorAll('[data-view]').forEach(button => button.addEventListener('click', () => switchView(button.dataset.view)));
document.querySelectorAll('[data-filter]').forEach(button => button.addEventListener('click', () => { currentFilter=button.dataset.filter; document.querySelectorAll('[data-filter]').forEach(b=>b.classList.toggle('active',b===button));render(); }));
$('mode').addEventListener('change',updateMode);
$('search').addEventListener('input',render);
$('clear-links').addEventListener('click',()=>{$('links').value='';$('links').focus();});
$('paste').addEventListener('click',()=>run($('paste'),async()=>{const text=await navigator.clipboard.readText();$('links').value+=($('links').value?'\n':'')+text;}));
$('import').addEventListener('click',()=>$('txt-file').click());
$('txt-file').addEventListener('change',()=>run($('import'),async()=>{const file=$('txt-file').files[0];if(!file)return;if(file.size>1000000)throw Error('TXT 最大为 1 MB，请分批导入。');$('links').value+=($('links').value?'\n':'')+await file.text();$('txt-file').value='';}));
for(const [button,start] of [['download',true],['add-only',false]]) $(button).addEventListener('click',()=>run($(button),async()=>{
  if(!$('links').value.trim())throw Error('先粘贴至少一个完整视频链接。');
  const result=await api('add',{text:$('links').value,options:options(),start});
  let message=`已添加 ${result.added} 条任务`+(result.duplicates?`，跳过 ${result.duplicates} 条重复记录`:'')+'。';
  if(result.errors.length)message+='\n'+result.errors.slice(0,4).map(x=>x.error+' '+x.url).join('\n');
  if(result.added && !result.errors.length)$('links').value='';
  toast(message,result.errors.length?12000:5000);
}));
for(const [button,action] of [['start-all','start'],['pause-all','pause'],['retry-all','retry'],['clear-done','clear_done']]) $(button).addEventListener('click',()=>run($(button),async()=>{await api('action',{action});}));
$('jobs').addEventListener('click',event=>{
  const button=event.target.closest('[data-action]');if(!button)return;
  const id=button.closest('[data-id]').dataset.id,action=button.dataset.action;
  if(action==='detail'){detailId=id;renderDetail();$('detail-dialog').showModal();return;}
  const job=state.jobs.find(item=>item.id===id);
  run(button,()=>api(action==='open'?'open':'action',action==='open'?{id,file:!(job && (job.items>1 || job.files.length>1))}:{id,action}));
});
$('close-detail').addEventListener('click',()=>$('detail-dialog').close());
$('detail-dialog').addEventListener('click',event=>{if(event.target===$('detail-dialog')){const r=$('detail-dialog').getBoundingClientRect();if(event.clientX<r.left||event.clientX>r.right||event.clientY<r.top||event.clientY>r.bottom)$('detail-dialog').close();}});
$('copy-log').addEventListener('click',()=>run($('copy-log'),async()=>{await navigator.clipboard.writeText($('detail-log').textContent);toast('日志已复制。');}));
$('detail-folder').addEventListener('click',()=>run($('detail-folder'),()=>api('open',{id:detailId})));
$('open-folder').addEventListener('click',()=>run($('open-folder'),()=>api('open',{})));
for(const [button,kind,target] of [['browse-folder','folder','folder'],['browse-cookies','cookies','cookies'],['browse-components','folder','components-folder']]) $(button).addEventListener('click',()=>run($(button),async()=>{const result=await api('browse',{kind},310000);if(result.path)$(target).value=result.path;}));
$('clear-cookies').addEventListener('click',()=>$('cookies').value='');
$('save-settings').addEventListener('click',()=>run($('save-settings'),async()=>{await api('settings',options());toast('设置已保存。继续或重试的任务会使用新的网络设置。');}));
for(const [button,update] of [['engine-retry',false],['install-engine',false],['update-engine',true]]) $(button).addEventListener('click',()=>run($(button),async()=>{await api('settings',options());await api('engine',{update});}));
$('engine-settings').addEventListener('click',()=>switchView('settings'));
$('engine-cancel').addEventListener('click',()=>run($('engine-cancel'),()=>api('engine-cancel',{})));
$('import-components').addEventListener('click',()=>run($('import-components'),async()=>{if(!$('components-folder').value.trim())throw Error('先选择存放组件的文件夹。');await api('engine-import',{folder:$('components-folder').value.trim()});toast('正在检查并导入本地组件。');}));
$('export').addEventListener('click',()=>run($('export'),async()=>{const response=await fetch('/api/export',{headers:{'X-FrameDock-Token':token}});if(!response.ok)throw Error('导出失败。');const blob=await response.blob();const url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download='FrameDock-下载记录.csv';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}));
$('exit').addEventListener('click',()=>run($('exit'),async()=>{await api('shutdown',{});clearTimeout(pollTimer);$('connection').textContent='○ 下载器已退出';toast('下载器已退出，未完成任务已保留。可以关闭此页面。',15000);}));
$('links').addEventListener('keydown',event=>{if((event.ctrlKey||event.metaKey)&&event.key==='Enter'){$('download').click();event.preventDefault();}});
poll();
