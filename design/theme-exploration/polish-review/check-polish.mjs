import {writeFile,mkdir} from 'node:fs/promises';
import assert from 'node:assert/strict';
const base='http://127.0.0.1:9336';
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
let pages=await(await fetch(base+'/json')).json();
const errors=[];
async function client(type){const target=pages.find(p=>p.type===type);assert(target,'browser '+type+' target');const ws=new WebSocket(target.webSocketDebuggerUrl);await new Promise(r=>ws.addEventListener('open',r,{once:true}));let n=0;const pending=new Map();ws.onmessage=e=>{const m=JSON.parse(e.data);if(m.method==='Runtime.exceptionThrown')errors.push(m.params.exceptionDetails);if(m.id){const q=pending.get(m.id);pending.delete(m.id);m.error?q.reject(m.error):q.resolve(m.result);}};const send=(method,params={})=>new Promise((resolve,reject)=>{const id=++n;pending.set(id,{resolve,reject});ws.send(JSON.stringify({id,method,params}));});await send('Runtime.enable');return{ws,send};}
const outer=await client('page');await outer.send('Runtime.evaluate',{expression:"if(location.href.includes('docket-flow-preview.html'))localStorage.clear()"});await outer.send('Page.reload',{ignoreCache:true});await sleep(700);pages=await(await fetch(base+'/json')).json();let inner=await client('iframe');
const evaluate=async(expression,awaitPromise=false)=>{const r=await inner.send('Runtime.evaluate',{expression,returnByValue:true,awaitPromise});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value;};
const click=selector=>evaluate(`(()=>{const b=document.querySelector(${JSON.stringify(selector)});if(!b)throw Error('Missing '+${JSON.stringify(selector)});if(b.disabled)throw Error('Disabled '+${JSON.stringify(selector)});b.click();return true})()`);
const scenario=async value=>{await evaluate(`(()=>{const s=document.querySelector('[data-review]');s.value=${JSON.stringify(value)};s.dispatchEvent(new Event('change',{bubbles:true}));})()`);await sleep(40);};
const input=async(selector,value)=>evaluate(`(()=>{const e=document.querySelector(${JSON.stringify(selector)});e.value=${JSON.stringify(value)};e.dispatchEvent(new Event('input',{bubbles:true}));})()`);
const get=selector=>evaluate(`document.querySelector(${JSON.stringify(selector)})?.textContent`);
const report={screens:[],interactions:[],errors};
const phase=process.argv[2]||'after';
const artifactDir=new URL(`./${phase}/`,import.meta.url);await mkdir(artifactDir,{recursive:true});
assert.equal(await evaluate(`document.querySelector('[data-review]').options.length`),11);
for(const test of [{name:'working',scenario:'working',width:1024},{name:'evidence',scenario:'evidence',width:1024},{name:'narrow-assistant',scenario:'evidence',width:720}]){
 await outer.send('Emulation.setDeviceMetricsOverride',{width:test.width+32,height:2200,deviceScaleFactor:1,mobile:false});
 for(const theme of ['light','dark']){
  await click(`[data-theme="${theme}"][type="button"]`);await scenario(test.scenario);
  if(test.name==='narrow-assistant')await click('[data-action="close-evidence"]');
  await sleep(150);
  const geometry=await evaluate(`(()=>{const a=document.querySelector('.dk-app'),r=a.getBoundingClientRect();return{width:r.width,bottom:r.bottom,overflow:document.documentElement.scrollWidth>innerWidth+1,bad:[...a.querySelectorAll('*')].filter(e=>e.getClientRects().length&&getComputedStyle(e).position!=='absolute'&&e.getBoundingClientRect().right>r.right+1).map(e=>e.className||e.tagName)}})()`);
  assert.equal(Math.round(geometry.width),test.width);assert(!geometry.overflow);assert.deepEqual(geometry.bad,[]);
  if(test.name==='working')assert(await evaluate(`!document.querySelector('[data-activity]').hidden && !document.querySelector('[data-submit]').disabled && document.querySelector('[data-submit]').dataset.action==='stop'`));
  if(test.name==='evidence')assert(await evaluate(`!document.querySelector('[data-inspector]').hidden && getComputedStyle(document.querySelector('.dk-reading-main')).display!=='none'`));
  const shot=await outer.send('Page.captureScreenshot',{format:'png',captureBeyondViewport:true,clip:{x:0,y:0,width:test.width+32,height:Math.ceil(geometry.bottom)+32,scale:1}});
  await writeFile(new URL(`${test.name}-${theme}.png`,artifactDir),Buffer.from(shot.data,'base64'));
  report.screens.push({...test,theme,geometry});
 }
}
if(phase==='after'){
 await scenario('working');
 assert(await evaluate(`document.querySelector('.dk-orb').getAnimations({subtree:true}).some(a=>a.playState==='running')`));
 const beforeStop=await evaluate(`document.querySelector('.dk-composer').getBoundingClientRect().width`);
 await click('[data-submit]');await sleep(100);
 assert(await evaluate(`document.querySelector('[data-activity]').hidden && document.querySelector('.dk-orb').getAnimations({subtree:true}).length===0`));
 assert.equal(await evaluate(`document.querySelector('.dk-composer').getBoundingClientRect().width`),beforeStop);
 report.interactions.push('Working Stop stays accessible; stopping removes orb animation and preserves composer width');
 await scenario('settings');await evaluate(`(()=>{const e=document.querySelector('[data-reduced]');e.checked=true;e.dispatchEvent(new Event('change',{bubbles:true}))})()`);await scenario('working');
 assert(await evaluate(`document.querySelector('.dk-orb').getAnimations({subtree:true}).length===0`));
 await scenario('settings');await evaluate(`(()=>{const e=document.querySelector('[data-reduced]');e.checked=false;e.dispatchEvent(new Event('change',{bubbles:true}))})()`);
 await inner.send('Emulation.setEmulatedMedia',{features:[{name:'prefers-reduced-motion',value:'reduce'}]});await scenario('working');
 assert(await evaluate(`document.querySelector('.dk-orb').getAnimations({subtree:true}).length===0`));
 await inner.send('Emulation.setEmulatedMedia',{features:[]});
 report.interactions.push('Both reduced-motion setting and OS preference render a static orb');
 await scenario('ready');await input('[data-draft]','Compare rent and notice.');await click('[data-submit]');await sleep(2350);
 assert.match(await get('[data-messages]'),/\$4,100/);assert(await evaluate(`document.querySelector('[data-activity]').hidden && document.querySelector('.dk-orb').getAnimations({subtree:true}).length===0`));
 await input('[data-draft]','Keep my next question');await click('[data-cite="a"]');await click('[data-action="close-evidence"]');await sleep(100);
 assert.equal(await evaluate(`document.querySelector('[data-draft]').value`),'Keep my next question');assert.equal(await evaluate(`document.activeElement.dataset.cite`),'a');
 report.interactions.push('Completion removes animation; citation close preserves draft and returns keyboard focus');
}
assert.deepEqual(errors,[]);await writeFile(new URL(`${phase}-report.json`,import.meta.url),JSON.stringify(report,null,2));
console.log(JSON.stringify(report,null,2));inner.ws.close();outer.ws.close();
