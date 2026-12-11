// Optional DOM/API integration test. Requires the development-only jsdom package.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {spawn} = require('node:child_process');
const {JSDOM, VirtualConsole} = require('jsdom');
const root = path.resolve(__dirname,'..');
const errors = [];
const virtualConsole = new VirtualConsole();
virtualConsole.on('jsdomError', e=>errors.push(e.message));
const delay = ms=>new Promise(resolve=>setTimeout(resolve,ms));
async function waitFor(check){for(let i=0;i<120;i++){if(check())return;await delay(30);}throw Error('DOM condition timed out');}
(async()=>{
  const child=spawn(process.env.PYTHON || 'python3',[path.join(__dirname,'ui_fixture.py')],{stdio:['ignore','pipe','inherit']});
  let dom;
  try {
    const info=await new Promise((resolve,reject)=>{let buffer='';child.stdout.on('data',data=>{buffer+=data;const end=buffer.indexOf('\n');if(end>=0)resolve(JSON.parse(buffer.slice(0,end)));});child.on('error',reject);child.on('exit',code=>{if(code)reject(Error('Fixture exited '+code));});});
    const base='http://127.0.0.1:'+info.port;
    dom=new JSDOM(fs.readFileSync(path.join(root,'web/index.html'),'utf8'),{url:base+'/#token='+info.token,runScripts:'outside-only',virtualConsole});
    const win=dom.window,doc=win.document;
    win.AbortSignal=global.AbortSignal;
    win.fetch=(url,opts)=>fetch(new URL(url,base),opts);
    Object.defineProperty(win.navigator,'clipboard',{value:{readText:async()=> 'https://vimeo.com/123',writeText:async()=>{}}});
    win.HTMLDialogElement.prototype.showModal=function(){this.open=true;};
    win.HTMLDialogElement.prototype.close=function(){this.open=false;};
    win.eval(fs.readFileSync(path.join(root,'web/app.js'),'utf8'));
    const $=id=>doc.getElementById(id);
    await waitFor(()=>$('connection').textContent.includes('已连接'));
    assert.ok($('folder').value.endsWith('downloads'));
    $('paste').click();await waitFor(()=>$('links').value.includes('vimeo.com'));
    $('links').value='https://vimeo.com/123\nhttps://youtu.be/abc123\nhttps://www.behance.net/gallery/456/project\nhttps://pin.it/Abc123\nhttps://www.facebook.com/reel/123456\nhttps://www.bilibili.com/video/BV1xx411c7mD?p=2';
    $('add-only').click();await waitFor(()=>$('metric-all').textContent==='06');
    assert.equal(doc.querySelectorAll('#jobs tr').length,6);
    assert.equal(doc.querySelectorAll('#jobs .video-icon.pi').length,1);
    assert.equal(doc.querySelectorAll('#jobs .video-icon.fb').length,1);
    assert.equal(doc.querySelectorAll('#jobs .video-icon.bili').length,1);
    assert.equal(doc.querySelectorAll('.state.paused').length,6);
    $('links').value='https://vimeo.com/123';$('add-only').click();await waitFor(()=>$('toast').textContent.includes('跳过 1 条重复'));
    assert.equal($('metric-all').textContent,'06');
    $('start-all').click();await waitFor(()=>doc.querySelectorAll('.state.queued').length===6);
    $('pause-all').click();await waitFor(()=>doc.querySelectorAll('.state.paused').length===6);
    $('search').value='vimeo.com';$('search').dispatchEvent(new win.Event('input'));
    assert.equal(doc.querySelectorAll('#jobs tr').length,1);
    doc.querySelector('[data-action="detail"]').click();assert.equal($('detail-dialog').open,true);
    $('close-detail').click();assert.equal($('detail-dialog').open,false);
    $('search').value='';$('search').dispatchEvent(new win.Event('input'));
    $('mode').value='mp3';$('mode').dispatchEvent(new win.Event('change'));assert.equal($('quality').disabled,true);
    doc.querySelector('[data-view="settings"]').click();assert.equal($('view-settings').hidden,false);
    $('concurrency').value='3';$('save-settings').click();await waitFor(()=>$('toast').textContent.includes('设置已保存'));
    const saved=await fetch(base+'/api/state',{headers:{'X-FrameDock-Token':info.token}}).then(x=>x.json());
    assert.equal(saved.settings.concurrency,3);assert.equal(saved.settings.mode,'mp3');
    $('components-folder').value=$('folder').value;
    $('import-components').click();await waitFor(()=>$('engine-message').textContent.includes('Imported:'));
    doc.querySelector('[data-view="help"]').click();assert.equal($('view-help').hidden,false);
    doc.querySelector('[data-view="completed"]').click();assert.equal($('empty').hidden,false);assert.equal($('view-queue').hidden,true);
    assert.deepEqual(errors,[]);
    console.log('DOM/API integration: batch entry, deduplication, pause/resume, search, details, formats/settings, and navigation passed; no JavaScript errors.');
  } finally {if(dom)dom.window.close();child.kill('SIGTERM');}
})().catch(error=>{console.error(error);process.exitCode=1;});
