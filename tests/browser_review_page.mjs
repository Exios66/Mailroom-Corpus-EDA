// Synthetic-only Chromium smoke test; no dependencies, corpus, or external requests.
// CHROME=/path/to/chrome node tests/browser_review_page.mjs [evidence-directory]
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import {spawn} from 'node:child_process';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';

const out=process.argv[2] || path.join(os.tmpdir(),'opencode','review-integrated-evidence');
fs.mkdirSync(out,{recursive:true});
const text='🧾 SYNTHETIC DOCUMENT ONLY\nProvide a signed claim form.\n<img src=x onerror="window.injected=true">\nEND OF COMPLETE SOURCE';
const quote='signed claim form', start=Array.from(text.split(quote)[0]).length;
const record={document_id:'SYNTH-001',field:'claim_checklist',document_sha256:createHash('sha256').update(text).digest('hex'),full_document_text:text,split:'train',candidate_status:'source_checks_passed',candidate_labels:['signed claim form','signed claim form - secondary'],correction_type:'array',batch:'8a',task:'claim_checklist',set:'pilot',existing_gt_fields:{claim_checklist:[]},evidence:[{start,end:start+quote.length,quote}],source_url:'javascript:alert(1)'};
let packet={schema:'mailroom-review-packet/v1',packet_id:'synthetic-packet-1',state_revision:'r1',decision_key:{NOT_REVIEWED:'Not reviewed',ACCEPT:'Accept source-checked proposal',CORRECT:'Supply replacement JSON',REJECT:'Reject',NEEDS_SOURCE:'Needs source'},records:[record,{...record,document_id:'SYNTH-002',field:'entity_name',batch:'9a',task:'corporate',set:'pilot',candidate_labels:'Example Corporation',dojo_type:'name',correction_type:'string',source_url:'https://example.invalid/source',model_outputs:[{model:'synthetic/model-a',value:'Example Corporation',status:'present',evidence:'Example Corporation',evidence_spans:[]},{model:'synthetic/model-b',value:null,status:'not_found',evidence:'',evidence_spans:[]}]}],launch_enabled:true,review_states:[],saved_decisions:[],saved_history:[],checkpoint_enabled:true,tracker:{name:'Synthetic campaign',loaded_target_fields:2,human_confirmed_fields:0,remaining_loaded_fields:2,checkpointed_fields:0,scope:'Synthetic tracker only; review is not task approval.',tasks:[{id:'A',task:'claim_checklist',status:'pending',documents_total:2,ready:1,reviewed:0,remaining:2,loaded_target_fields:1},{id:'B',task:'corporate',status:'approved',documents_total:1,ready:1,reviewed:1,remaining:0,loaded_target_fields:1}]}};
const template=fs.readFileSync(new URL('../src/mailroom_eda/labeling/review_page.html',import.meta.url),'utf8');
packet.revision_queue=[{document_id:'SYNTH-PRODUCTION',field:'entity_name',source_dataset:'synthetic/public',source_revision:'public-sha',split:'test',status:'human_confirmed',value:'Example Corporation'}];
Object.assign(packet.tracker,{private_source:{repo:'synthetic/private',revision:'private-sha',status:'connected'},campaign_file:'synthetic/campaign.yaml',approval_file:'synthetic/approvals.yaml'});
assert.equal(template.split('__REVIEW_PACKET_JSON__').length-1,1);
assert(!template.includes('innerHTML'));
let saves=0, checkpoints=0, failSave=false, posts=[];
const checks=['Unicode offsets','full source','no HTML injection','safe source URLs','native values','task filters','save contract','receipt/history hydration','localStorage resume','same-revision reload','409 retains draft','changed-revision explicit discard','checkpoint','model answers table','launch panel targets and kind labels','loud preflight checklist','api key cleared and never stored','typed-cap confirmation','status polling and reload'];
const check=(name)=>checks.push(name);
// Launch mock: the real checks live in tests/test_labeling_launch.py; this serves the shapes the page renders.
const SECRET='sk-or-v1-BROWSER-SECRET-key-4411';
const launch={preflights:[], starts:[], statusReads:0, state:'idle', reloads:0};
const launchTargets=[
  {id:'campaign:1.1',group:'Campaign',title:'1.1 · cuad / calibration',task:'cuad',set:'calibration',models:['synthetic/model-a'],reasoning:'low',cap_usd:0.3,needs:[],kind:'qualification',kind_label:'Qualification \u2014 re-labels gold documents to score models',status:'ready',blocker:'',models_resolved:true},
  {id:'campaign:7a',group:'Campaign',title:'7a · correspondence / pilot',task:'correspondence',set:'pilot',models:['synthetic/model-a'],reasoning:'off',cap_usd:0.15,needs:[],kind:'labeling',kind_label:'Labeling \u2014 documents that need labels',status:'ready',blocker:'',models_resolved:true},
  {id:'trial:correspondence',group:'Public trial',title:'correspondence · correspondence / remainder (public dataset)',task:'correspondence',set:'remainder',models:['synthetic/model-a','synthetic/model-b'],reasoning:{'synthetic/model-a':'off','synthetic/model-b':'low'},description:'DeepSeek runs at reasoning off in trials.',cap_usd:0.25,needs:[],kind:'labeling',kind_label:'Labeling \u2014 documents that need labels',status:'ready',blocker:'',models_resolved:true}];
function launchItems(body){
  const items=[{id:'launch_enabled',title:'Launching is enabled',status:'pass',detail:'enabled',fix:''}];
  if(!/^[A-Z]{2,6}$/.test(body.initials||'')) items.push({id:'initials',title:'Operator initials',status:'fail',detail:'bad initials',fix:'enter 2-6 capital letters, e.g. JB'});
  else items.push({id:'initials',title:'Operator initials',status:'pass',detail:body.initials,fix:''});
  items.push({id:'ping',title:'Route not pinged',status:'warn',detail:'older than 24h',fix:'run ping'},{id:'hf_checkpoint',title:'HF checkpoint',status:'skip',detail:'trials are not checkpointed',fix:''});
  return items;
}
const server=http.createServer(async(req,res)=>{
  res.setHeader('Cache-Control','no-store');
  if(req.url==='/review.html') {res.setHeader('Content-Type','text/html');res.end(template.replace('__REVIEW_PACKET_JSON__',JSON.stringify(packet).replaceAll('<','\\u003c')));return;}
  if(req.url==='/axe.js') {res.setHeader('Content-Type','text/javascript');if(!process.env.AXE_PATH){res.writeHead(404);res.end();return;}res.end(fs.readFileSync(process.env.AXE_PATH));return;}
  res.setHeader('Content-Type','application/json');
  if(req.url==='/review-data.json') {launch.reloads++;res.end(JSON.stringify(packet));return;}
  if(req.url==='/review-state.json') {res.end(JSON.stringify({packet_id:packet.packet_id,state_revision:packet.state_revision,review_states:packet.review_states,saved_decisions:packet.saved_decisions,saved_history:packet.saved_history,tracker:packet.tracker}));return;}
  if(req.url==='/api/launch/options') {res.end(JSON.stringify({enabled:true,campaign:'synthetic',targets:launchTargets,trial:{default_documents:2,max_documents:5,cap_ceiling_usd:0.25}}));return;}
  if(req.url==='/api/launch/status') {
    launch.statusReads++;
    if(launch.state==='running'&&launch.statusReads>launch.runningSince+1) launch.state='succeeded';
    res.end(JSON.stringify({state:launch.state,target:launch.state==='idle'?null:{id:'campaign:7a',cap_usd:0.15},started_utc:null,finished_utc:null,log_tail:launch.state==='idle'?[]:['chunk 7a started','1 call done'],result:launch.state==='succeeded'?{spent_usd:0.0012,packet:'7a/7a-review-data.json'}:null,error:null}));return;}
  let raw=''; for await(const chunk of req) raw+=chunk;
  const body=JSON.parse(raw || '{}');
  if(req.url==='/api/launch/preflight') {
    launch.preflights.push(body);const items=launchItems(body);const can=items.every(i=>i.status!=='fail');
    res.end(JSON.stringify({items,projection:can?{documents:2,calls:4,cost_usd:0.0123}:null,can_launch:can,target:body.target}));return;}
  if(req.url==='/api/launch/start') {
    launch.starts.push(body);
    if(body.confirm!==String(body.cap_usd)){res.writeHead(409);res.end(JSON.stringify({error:'preflight failed: confirm',items:[{id:'confirm',title:'Typed confirmation matches the cap',status:'fail',detail:'mismatch',fix:'type the cap again'}]}));return;}
    launch.state='running';launch.runningSince=launch.statusReads;res.end(JSON.stringify({started:true,status:{state:'running',target:{id:body.target,cap_usd:body.cap_usd},log_tail:['starting'],result:null,error:null}}));return;}
  if(req.url==='/api/reviews') {
    if(failSave) {res.writeHead(409);res.end(JSON.stringify({error:'synthetic revision conflict'}));return;}
    posts.push(body); saves++;
    packet={...packet,state_revision:'r'+(saves+1),saved_decisions:body.decisions,saved_history:body.history,review_states:[{document_id:record.document_id,field:record.field,status:'human_confirmed'}],tracker:{...packet.tracker,human_confirmed_fields:1,remaining_loaded_fields:1}};
    res.end(JSON.stringify({receipt_id:'synthetic-receipt-'+saves,changed_fields:body.decisions.length,
      data:{packet_id:packet.packet_id,state_revision:packet.state_revision,review_states:packet.review_states,
            saved_decisions:packet.saved_decisions,saved_history:packet.saved_history,tracker:packet.tracker}}));return;
  }
  if(req.url==='/api/checkpoint') {assert.deepEqual(body,{packet_id:packet.packet_id,confirm:true});checkpoints++;packet={...packet,state_revision:'checkpoint-1',tracker:{...packet.tracker,checkpointed_fields:1}};res.end(JSON.stringify({checkpointed:true}));return;}
  res.writeHead(404);res.end('{}');
});
await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
const chrome=spawn(process.env.CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',['--headless=new',...(process.env.CHROME_NO_SANDBOX?['--no-sandbox']:[]),'--remote-debugging-port=0','--user-data-dir='+path.join(out,'chrome-profile'),'--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-component-update','--window-size=1440,1100','about:blank'],{stdio:['ignore','ignore','pipe']});
let ws,session,sequence=0;const pending=new Map(),errors=[];
try {
  const address=await new Promise((resolve,reject)=>{let output='';chrome.stderr.on('data',d=>{output+=d;const m=output.match(/DevTools listening on (ws:\/\/[^\s]+)/);if(m)resolve(m[1]);});chrome.on('error',reject);chrome.on('exit',code=>reject(Error('Chrome exit '+code)));});
  ws=new WebSocket(address);await new Promise(resolve=>ws.addEventListener('open',resolve,{once:true}));
  ws.addEventListener('message',event=>{const m=JSON.parse(event.data);if(m.id){const p=pending.get(m.id);pending.delete(m.id);m.error?p.reject(Error(JSON.stringify(m.error))):p.resolve(m.result);}else if(m.method==='Runtime.exceptionThrown') errors.push(m.params);else if(m.method==='Page.javascriptDialogOpening'){try{call('Page.handleJavaScriptDialog',{accept:true})}catch(exc){}}});
  const evaluateAndRetry=async(method,params)=>{for(let attempt=0;;attempt++){try{return await call(method,params)}catch(exc){if(attempt>1||!/navigated or closed/i.test(exc.message))throw exc}}};
  function call(method,params={},sid=session){const id=++sequence;return new Promise((resolve,reject)=>{pending.set(id,{resolve,reject});ws.send(JSON.stringify({id,method,params,...(sid?{sessionId:sid}:{})}));});}
  async function evaluate(expression){
    for (let attempt=0; attempt<40; attempt++){
      try { const r=await call('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});
        if (r.exceptionDetails) throw Error(JSON.stringify(r.exceptionDetails));
        return r.result.value; }
      catch (exc) { if (!/navigated or closed/i.test(String(exc))) throw exc;
        await new Promise(resolve=>setTimeout(resolve,50)); } }
    throw Error('target context unavailable');
  }
  async function waitFor(expression){await evaluate(`new Promise((resolve,reject)=>{const end=Date.now()+5000;function check(){if(${expression})resolve(true);else if(Date.now()>end)reject(Error('Condition timeout'));else requestAnimationFrame(check);}check();})`);}
  async function screenshot(name){const r=await call('Page.captureScreenshot',{format:'png',captureBeyondViewport:true});fs.writeFileSync(path.join(out,name+'.png'),Buffer.from(r.data,'base64'));}
  async function input(id,value){await evaluate(`$('${id}').value=${JSON.stringify(value)};$('${id}').dispatchEvent(new Event('input',{bubbles:true}));`);}
  const target=await call('Target.createTarget',{url:'about:blank'},null);
  session=(await call('Target.attachToTarget',{targetId:target.targetId,flatten:true},null)).sessionId;
  await call('Page.enable');await call('Runtime.enable');
  await call('Browser.setDownloadBehavior',{behavior:'allow',downloadPath:out},null);
  await call('Page.navigate',{url:`http://127.0.0.1:${server.address().port}/review.html`});
  await waitFor(`document.getElementById('save') && !$('save').disabled`);
  assert.equal(await evaluate(`$('source').textContent`),text);
  await evaluate(`autosaveEnabled=false`);
  assert.equal(await evaluate(`document.querySelector('#source mark').textContent`),quote);
  assert.equal(await evaluate(`document.querySelectorAll('#source img, #links a').length`),0);
  assert.match(await evaluate(`$('tasks').textContent`),/pending/);
  assert.match(await evaluate(`$('revision-queue').textContent`),/SYNTH-PRODUCTION.*public-sha.*test.*human_confirmed/s);
  assert.match(await evaluate(`$('tracker-source').textContent`),/private-sha.*connected.*synthetic\/campaign.yaml/s);
  await evaluate(`$('task-filter').value='completed';$('task-filter').dispatchEvent(new Event('change'));`);
  assert.match(await evaluate(`$('tasks').textContent`),/approved/);
  assert.doesNotMatch(await evaluate(`$('tasks').textContent`),/pending/);
  await screenshot('01-source-tracker-highlight');
  await evaluate(`$('target').value='0';$('target').dispatchEvent(new Event('change'));`);
  await input('decision','ACCEPT');await input('initials','AB');await input('notes','Synthetic source verified.');
  assert.equal(await evaluate(`$('checkpoint').disabled`),true);
  await evaluate(`$('save').click()`);await waitFor(`!busy && !dirty`);
  assert.equal(saves,1);assert.equal(posts[0].state_revision,'r1');assert.equal(posts[0].decisions[0].decision,'ACCEPT');
  // The real server rejects a decision without a timestamp (review_page.validate_return).
  assert.ok(!Number.isNaN(Date.parse(posts[0].decisions[0].updated_at)),'edited decision must carry updated_at');assert.equal(posts[0].history.length,3);
  const noOpBefore=await evaluate(`({history:history.length,updated_at:decision().updated_at,dirty})`);
  await input('decision','ACCEPT');
  assert.deepEqual(await evaluate(`({history:history.length,updated_at:decision().updated_at,dirty})`),noOpBefore,
    'reselecting ACCEPT does not change history, timestamp or dirty state');
  check('unchanged decision produces no journal entry');
  await screenshot('02-saved-server-confirmed');
  await evaluate(`delete document.body.dataset.reviewReady`); // old document must not satisfy the reload wait
  await call('Page.reload');await waitFor(`document.body.dataset.reviewReady==='1'`);
  assert.equal(await evaluate(`$('target').value`),'1','reopening advances from the saved target to the next pending target');
  assert.match(await evaluate(`$('review-progress-text').textContent`),/1 \/ 2 targets reviewed and saved/);
  assert.equal(await evaluate(`$('review-progress').value`),1);
  await evaluate(`$('target').value='0';$('target').dispatchEvent(new Event('change'));`);
  assert.equal(await evaluate(`$('decision').value`),'ACCEPT');
  assert.equal(await evaluate(`history.length`),3,'recovered history must not be fabricated');
  check('saved progress and next-pending resume after page reload');
  await evaluate(`$('export').click()`);
  await screenshot('03-reloaded-receipt');
  await evaluate(`window.confirm=()=>true;$('checkpoint').click()`);await waitFor(`!busy && packet.state_revision==='checkpoint-1'`);
  assert.equal(checkpoints,1);
  await input('notes','Keep this local draft.');
  await evaluate(`$('reload').click()`);await waitFor(`!busy`);
  assert.equal(await evaluate(`$('notes').value`),'Keep this local draft.');
  // A real reload exercises localStorage restoration rather than only an in-memory refresh.
  await evaluate(`window.onbeforeunload=null`);
  await evaluateAndRetry('Page.navigate',{url:'about:blank'});
  // CDP bypasses the synthetic tab's beforeunload prompt without altering the production page.
  await call('Page.navigate',{url:`http://127.0.0.1:${server.address().port}/review.html`});
  await waitFor(`document.getElementById('save') && !$('save').disabled`);
  assert.equal(await evaluate(`$('notes').value`),'Keep this local draft.');
  failSave=true;
  await evaluate(`$('save').click()`);await waitFor(`!busy`);
  assert.match(await evaluate(`$('message').textContent`),/409.*Draft retained/s);
  assert.equal(await evaluate(`$('notes').value`),'Keep this local draft.');
  packet={...packet,state_revision:'other-reviewer'};
  await evaluate(`$('reload').click()`);await waitFor(`!busy`);
  assert.equal(await evaluate(`$('discard').hidden`),false);assert.equal(await evaluate(`$('save').disabled`),true);
  await screenshot('04-stale-draft-preserved');
  await evaluate(`window.confirm=()=>true;$('discard').click()`);await waitFor(`!busy && !pendingData`);
  assert.equal(await evaluate(`$('notes').value`),'Synthetic source verified.');
  await evaluate(`$('target').value='1';$('target').dispatchEvent(new Event('change'));`);
  assert.match(await evaluate(`$('values').textContent`),/Example Corporation/);
  assert.equal(await evaluate(`document.querySelector('#links a').protocol`),'https:');
  await screenshot('05-native-field');
  // Model answers: one row per model with value, status and evidence quote.
  assert.match(await evaluate(`$('model-answers').textContent`),/synthetic\/model-a.*Example Corporation.*Present.*Example Corporation/s);
  assert.match(await evaluate(`$('model-answers').textContent`),/synthetic\/model-b.*No value.*Not found.*No evidence quote/s);
  assert.equal(await evaluate(`document.querySelectorAll('#model-answers tr').length`),3);
  await evaluate(`$('target').value='0';$('target').dispatchEvent(new Event('change'));`);
  assert.equal(await evaluate(`!!$('model-answers')`),false,'no model_outputs, no table');
  // Per-label items: keep/drop single labels; the kept items build the CORRECT replacement.
  assert.match(await evaluate(`document.querySelector('#item-picker summary').textContent`),/2 of 2 kept/);
  await evaluate(`[...document.querySelectorAll('#item-picker .chips .chip')][0].click()`);
  assert.match(await evaluate(`document.querySelector('#item-picker summary').textContent`),/1 of 2 kept/);
  // Manual keep/drop survives navigation away and back (the saved-draft adoption must not
  // re-stomp picker state on re-render).
  await evaluate(`$('target').value='1';$('target').dispatchEvent(new Event('change'));`);
  await evaluate(`$('target').value='0';$('target').dispatchEvent(new Event('change'));`);
  assert.match(await evaluate(`document.querySelector('#item-picker summary').textContent`),/1 of 2 kept/,
    'manual keep/drop survives target navigation');
  await evaluate(`[...document.querySelectorAll('#item-picker input')][1].value='signed claim form (edited)';[...document.querySelectorAll('#item-picker input')][1].dispatchEvent(new Event('input',{bubbles:true}));`);
  await evaluate(`[...document.querySelectorAll('#item-picker button')].at(-1).click()`);
  assert.equal(await evaluate(`$('decision').value`),'CORRECT');
  assert.deepEqual(JSON.parse(await evaluate(`$('correction').value`)),['signed claim form (edited)']);
  assert.match(await evaluate(`$('message').textContent`),/kept items/);
  check('per-label item picker and kept-array correction');
  // Apply guards: an all-dropped selection cannot save (use REJECT), and a blank-edit
  // item cannot ride as an empty label — both reported loudly instead of silently.
  // State here: item 0 dropped, item 1 kept with its edit — so one click zeroes it.
  await evaluate(`[...document.querySelectorAll('#item-picker .chips .chip')][1].click()`);  // drop item 2 of 2
  await evaluate(`[...document.querySelectorAll('#item-picker button')].at(-1).click()`);
  assert.match(await evaluate(`$('message').textContent`),/Every label is dropped/);
  await evaluate(`[...document.querySelectorAll('#item-picker .chips .chip')][1].click()`);   // un-drop one
  await evaluate(`[...document.querySelectorAll('#item-picker input')][1].value='';[...document.querySelectorAll('#item-picker input')][1].dispatchEvent(new Event('input',{bubbles:true}));`);
  await evaluate(`[...document.querySelectorAll('#item-picker button')].at(-1).click()`);
  assert.match(await evaluate(`$('message').textContent`),/Drop empty-edited items/);
  await evaluate(`[...document.querySelectorAll('#item-picker input')][1].value='signed claim form (edited)';[...document.querySelectorAll('#item-picker input')][1].dispatchEvent(new Event('input',{bubbles:true}));`);
  await evaluate(`[...document.querySelectorAll('#item-picker button')].at(-1).click()`);
  await screenshot('06-item-picker-perlabel');
  // Next pending jumps the only undecided target (synthetic record 1).
  await evaluate(`$('next-pending').click()`);
  assert.equal(await evaluate(`$('target').value`),'1');
  check('next-pending navigation');
  // Sticky reviewer initials: typing them once pre-fills the next target's decision.
  assert.equal(await evaluate(`$('target').value`),'1');
  await evaluate(`$('target').value='0';$('target').dispatchEvent(new Event('change'));`);
  assert.equal(await evaluate(`$('initials').value`),'AB','remembered initials pre-fill the next target');
  await evaluate(`$('target').value='1';$('target').dispatchEvent(new Event('change'));`);
  assert.equal(await evaluate(`$('initials').value`),'AB','the remembered initials fill the field');
  assert.equal(await evaluate(`decisions.get('SYNTH-002\\nentity_name').reviewer_initials`),'',
    'opening an undecided target does not write the initials into it (it would look unsaved)');
  check('sticky reviewer initials across targets');
  // Bulk accept: one click marks the verified undecided targets of the batch with the
  // reviewer's own initials — the agent accelerates, the human still owns the decision.
  await evaluate(`$('target').value='1';$('target').dispatchEvent(new Event('change'));`);
  await evaluate(`$('bulk-accept').click()`);
  assert.match(await evaluate(`$('message').textContent`),/1 verified targets?/);
  assert.equal(await evaluate(`$('decision').value`),'ACCEPT');
  assert.equal(await evaluate(`decisions.get('SYNTH-002\\nentity_name').corrected_labels_json`),'',
    'the ACCEPT clears any stale picker draft (it rides the candidate, never a correction)');
  assert.equal(await evaluate(`decisions.get('SYNTH-002\\nentity_name').decision`),'ACCEPT',
    'bulk accept marked the verified undecided target of the batch the review cursor sits in');
  check('bulk accept verified batch with sticky initials');
  // Production records can carry no batch ids: bulk refuses and says so, no blanket accept.
  await evaluate(`records[0].batch='';records[0].chunk='';`);
  await evaluate(`$('target').value='0';$('target').dispatchEvent(new Event('change'));`);
  await evaluate(`$('bulk-accept').click()`);
  assert.match(await evaluate(`$('message').textContent`),/no batch header/);
  assert.equal(await evaluate(`[...decisions.values()].filter((d)=>d.decision==='ACCEPT').length`),1,
    'without a batch ids the click refuses instead of accepting everything');
  await evaluate(`records[0].batch='8a';`);
  // Batched generation alignment: the review list is grouped per labeling batch and the
  // record header shows the batch's task/set/slice line.
  const batches=await evaluate(`(()=>{const t=$('target');return {optgroups:[...t.children].filter(c=>c.tagName==='OPTGROUP').map(g=>g.label), seen:[...t.querySelectorAll('option')].map(o=>o.value)};})()`);
  assert.equal(batches.optgroups[0],'8a · Claim checklist / pilot — 1/1 decided');
  assert.equal(batches.optgroups[1],'9a · Corporate / pilot — 1/1 decided');
  assert.deepEqual(batches.seen,['0','1']);
  await evaluate(`$('target').value='0';$('target').dispatchEvent(new Event('change'));`);
  assert.match(await evaluate(`$('values').textContent`),/batch 8a .* pilot · Claim checklist/);
  check('batch-grouped target list and batch chip');
  // Tabs: the launcher, the review interface and the campaign tracker are separate
  // views — one visible at a time — so the page stays navigable.
  await evaluate(`showTab('tracker')`);
  assert.equal(await evaluate(`$('tracker-view').hidden`),false);
  assert.equal(await evaluate(`$('review-view').hidden`),true);
  assert.equal(await evaluate(`$('launch-view').hidden`),true);
  await evaluate(`showTab('review')`);
  assert.equal(await evaluate(`$('review-view').hidden`),false);
  await evaluate(`showTab('launch')`);
  check('launcher / review / tracker tab switching');
  // Keyboard: ARIA tabs pattern — arrows cycle selection (focus follows it),
  // Home/End jump, and only the active tab stays in the tab order.
  assert.equal(await evaluate(`$('tab-review').tabIndex`),-1);
  assert.equal(await evaluate(`$('tab-launch').tabIndex`),0);
  await evaluate(`$('tab-launch').focus()`);
  await evaluate(`$('tab-launch').dispatchEvent(Object.assign(new KeyboardEvent('keydown',{key:'ArrowRight',bubbles:true,cancelable:true})))`);
  assert.equal(await evaluate(`$('tab-review').getAttribute('aria-selected')`),'true','ArrowRight moves to the next tab');
  assert.equal(await evaluate(`document.activeElement.id`),'tab-review','focus follows the selection');
  await evaluate(`document.activeElement.dispatchEvent(Object.assign(new KeyboardEvent('keydown',{key:'Home',bubbles:true,cancelable:true})))`);
  assert.equal(await evaluate(`$('tab-launch').getAttribute('aria-selected')`),'true','Home jumps to the first tab');
  await evaluate(`document.activeElement.dispatchEvent(Object.assign(new KeyboardEvent('keydown',{key:'ArrowLeft',bubbles:true,cancelable:true})))`);
  assert.equal(await evaluate(`$('tab-tracker').getAttribute('aria-selected')`),'true','selection wraps backwards');
  check('tab keyboard: arrow/home/end with roving tabindex');
  // A11y invariants that hold in every run (the axe-core pass when AXE_PATH is set
  // scans the whole document; these are the landmarks/roles it validates).
  const a11y=await evaluate(`(()=>{const tabs=[...document.querySelectorAll('#tabs [role="tab"]')];
    return {mains:document.querySelectorAll('main').length,
            header:!!document.querySelector('header h1'),
            panels:document.querySelectorAll('[role="tabpanel"]').length,
            labelled:tabs.every((t)=>t.getAttribute('aria-controls') && document.getElementById(t.getAttribute('aria-controls'))),
            selected:tabs.filter((t)=>t.getAttribute('aria-selected')==='true').length};})()`);
  assert.equal(a11y.mains,1);assert.ok(a11y.header);
  assert.equal(a11y.panels,3);assert.ok(a11y.labelled);assert.equal(a11y.selected,1);
  check('single main landmark, headered page, labelled tab panels');
  // Batch-scoped next pending: with both targets undecided, Shift+N stays inside the
  // cursor's batch (record 0 is batch 8a's only member) while N searches globally.
  const saved0=await evaluate(`decisions.get('SYNTH-001\\nclaim_checklist')`), saved1=await evaluate(`decisions.get('SYNTH-002\\nentity_name')`);
  await evaluate(`decisions.set('SYNTH-001\\nclaim_checklist',{decision:'NOT_REVIEWED'});decisions.set('SYNTH-002\\nentity_name',{decision:'NOT_REVIEWED'});`);
  await evaluate(`$('target').value='0';$('target').dispatchEvent(new Event('change'));`);
  await evaluate(`document.activeElement.dispatchEvent(Object.assign(new KeyboardEvent('keydown',{key:'N',shiftKey:true,bubbles:true,cancelable:true})))`);
  assert.equal(await evaluate(`$('target').value`),'0','Shift+N stays within the cursor batch');
  await evaluate(`document.activeElement.dispatchEvent(Object.assign(new KeyboardEvent('keydown',{key:'N',bubbles:true,cancelable:true})))`);
  assert.equal(await evaluate(`$('target').value`),'1','plain N searches the whole list');
  await evaluate(`decisions.set('SYNTH-001\\nclaim_checklist',${JSON.stringify(saved0)});decisions.set('SYNTH-002\\nentity_name',${JSON.stringify(saved1)});`);
  assert.match(await evaluate(`$('kbd-legend').textContent`),/Shift\+N next pending in batch/);
  check('batch-scoped next pending and keyboard legend');
  // Batch jump select mirrors batches with pending counts and lands on the pending target.
  await evaluate(`decisions.set('SYNTH-001\\nclaim_checklist',{decision:'NOT_REVIEWED'});decisions.set('SYNTH-002\\nentity_name',{decision:'NOT_REVIEWED'});`);
  const jumpData=await evaluate(`(()=>{const s=$('batch-jump');return [...s.options].map((o)=>o.text+':'+o.value);})()`);
  assert.notEqual(jumpData.length,0,'batch jump lists the packet batches');
  const nineA=jumpData.find((t)=>t.startsWith('9a'));
  assert.ok(/pending of 1/.test(nineA), 'batch label shows pending counts: '+nineA);
  await evaluate(`$('batch-jump').value='9a';$('batch-jump').dispatchEvent(new Event('change'));`);
  assert.equal(await evaluate(`$('target').value`),'1','the jump lands on record 1 (the only pending target of batch 9a)');
  await evaluate(`decisions.set('SYNTH-001\\nclaim_checklist',${JSON.stringify(saved0)});decisions.set('SYNTH-002\\nentity_name',${JSON.stringify(saved1)});`);
  check('batch jump select navigates to a batch first pending');
  // Manual source verification + model attribution: a candidate that failed the
  // automated source checks can now be ACCEPTed after the reviewer verifies it against
  // the full source, and the decision records which model(s) produced the verified value.
  await evaluate(`$('target').value='1';$('target').dispatchEvent(new Event('change'));`);
  const ticked=await evaluate(`(()=>{[...document.querySelectorAll('#model-answers input')][0].click();return decisions.get('SYNTH-002\\nentity_name').verified_outputs;})()`);
  assert.deepEqual(ticked,[{model:'synthetic/model-a',pass:null}],'ticking a model row records the exact run');
  const unticked=await evaluate(`(()=>{[...document.querySelectorAll('#model-answers input')][0].click();return decisions.get('SYNTH-002\\nentity_name').verified_outputs;})()`);
  assert.deepEqual(unticked,[],'unticking removes the run (the handler calls the run matcher, not the cell)');
  assert.deepEqual(errors,[],'ticking and unticking a model row throws nothing');
  await evaluate(`[...document.querySelectorAll('#model-answers input')][0].click()`);
  // "Use value" turns the verified model answer into the CORRECT replacement in one click.
  await evaluate(`[...document.querySelectorAll('#model-answers button')][0].click()`);
  assert.equal(await evaluate(`$('decision').value`),'CORRECT','use-value selects CORRECT');
  assert.equal(JSON.parse(await evaluate(`$('correction').value`)),'Example Corporation',
    'the correction carries the model value byte-for-byte');
  await evaluate(`$('decision').value='ACCEPT';$('decision').dispatchEvent(new Event('input'));`);
  await evaluate(`records[1].candidate_status='needs_source_review';renderTarget();`);
  assert.equal(await evaluate(`$('manual-wrap').hidden`),false,'blocked candidates expose the manual-verification checkbox');
  await evaluate(`$('decision').value='ACCEPT';$('decision').dispatchEvent(new Event('input'));`);
  assert.equal(await evaluate(`validate()`),false,'blocked ACCEPT without manual verification is refused');
  assert.match(await evaluate(`$('message').textContent`),/I verified this value against the full source myself/);
  await evaluate(`$('manual-verify').click()`);
  assert.equal(await evaluate(`validate()`),true,'manual verification unblocks the ACCEPT');
  assert.equal(await evaluate(`decisions.get('SYNTH-002\\nentity_name').manual_source_verification`),true,
    'the verification flag travels with the decision');
  await evaluate(`records[1].candidate_status='source_checks_passed';decisions.set('SYNTH-002\\nentity_name',${JSON.stringify(saved1)});persist();$('target').value='1';$('target').dispatchEvent(new Event('change'));`);
  check('manual source verification and per-model attribution');
  // ACCEPT confirms the candidate, so an empty proposal cannot be accepted.
  // An unchecked candidate with no value reports the empty value first, as decisionProblem does.
  await evaluate(`records[1].candidate_labels=null;records[1].candidate_status='source_checks_failed';renderTarget();$('manual-verify').checked=false;$('decision').value='ACCEPT';$('decision').dispatchEvent(new Event('input'));`);
  assert.equal(await evaluate(`validate()`),false,'ACCEPT on an empty candidate is refused');
  assert.match(await evaluate(`$('message').textContent`),/no candidate value to approve/);
  assert.match(await evaluate(`decisionProblem(decisions.get('SYNTH-002\\nentity_name'),records[1])`),/no candidate value/);
  await evaluate(`records[1].candidate_labels='Example Corporation';records[1].candidate_status='source_checks_passed';decisions.set('SYNTH-002\\nentity_name',${JSON.stringify(saved1)});persist();renderTarget();`);
  // Save refused for another target: the page moves there and focuses the control to fix.
  const refusedFocus=await evaluate(`(async()=>{const k='SYNTH-002\\nentity_name';const keep=decisions.get(k);
    decisions.set(k,{...keep,decision:'REJECT',reviewer_initials:''});$('target').value='0';$('target').dispatchEvent(new Event('change'));
    dirty=true;$('save').click();const end=Date.now()+5000;while(busy&&Date.now()<end)await new Promise((r)=>setTimeout(r,10));
    const out={target:current,focus:document.activeElement&&document.activeElement.id,message:$('message').textContent};
    out.tab=$('review-view').hidden?'other':'review';
    decisions.set(k,keep);persist();$('target').value='1';$('target').dispatchEvent(new Event('change'));showTab('launch');return out;})()`);
  assert.equal(refusedFocus.tab,'review','a refusal from another tab shows the review tab');
  assert.equal(refusedFocus.target,1,'Save moves to the target that cannot be saved');
  assert.match(refusedFocus.message,/Cannot save: reviewer initials/);
  assert.equal(refusedFocus.focus,'initials','focus lands on the control to fix');
  // Save refused on the target on screen, clicked from another tab: same landing as above.
  const currentRefusal=await evaluate(`(async()=>{const k='SYNTH-002\\nentity_name';const keep=decisions.get(k);
    records[1].candidate_labels=null;decisions.set(k,{...keep,decision:'ACCEPT',reviewer_initials:'AB'});
    $('target').value='1';$('target').dispatchEvent(new Event('change'));showTab('launch');
    dirty=true;$('save').click();const end=Date.now()+5000;while(busy&&Date.now()<end)await new Promise((r)=>setTimeout(r,10));
    const out={focus:document.activeElement&&document.activeElement.id,message:$('message').textContent,
      tab:$('review-view').hidden?'other':'review'};
    records[1].candidate_labels='Example Corporation';decisions.set(k,keep);persist();renderTarget();showTab('launch');return out;})()`);
  assert.equal(currentRefusal.tab,'review','a refusal of the current target from another tab shows the review tab');
  assert.match(currentRefusal.message,/no candidate value to approve/);
  assert.equal(currentRefusal.focus,'decision','focus lands on the decision to change');
  // A decision made before initials were typed: the field shows the remembered initials, and
  // Save adopts them instead of refusing a target whose initials are visibly filled in.
  const adopted=await evaluate(`(()=>{const k='SYNTH-002\\nentity_name';const keep=decisions.get(k);
    localStorage.setItem(storageKey+'/initials','AB');decisions.set(k,{...keep,decision:'REJECT',reviewer_initials:''});
    $('target').value='1';$('target').dispatchEvent(new Event('change'));
    const shown=$('initials').value, before=decisionProblem(decisions.get(k),records[1]);
    adoptShownInitials();const out={shown,before,after:decisionProblem(decisions.get(k),records[1]),stored:decisions.get(k).reviewer_initials};
    decisions.set(k,keep);persist();renderTarget();return out;})()`);
  assert.equal(adopted.shown,'AB','the field shows the remembered initials');
  assert.match(adopted.before,/initials/,'before Save the stored initials are blank');
  assert.equal(adopted.stored,'AB','Save adopts the initials shown for the target');
  assert.equal(adopted.after,'','the target is then savable');
  // A schema-blocked target: the portal stores ACCEPT as reviewed-needs-schema without a value,
  // so an empty candidate is no reason to refuse it.
  const blockedAccept=await evaluate(`(()=>{const keepStates=packet.review_states;records[1].candidate_labels=null;
    const plain=hasCandidate(records[1]);
    packet.review_states=[{document_id:'SYNTH-002',field:'entity_name',status:'awaiting_review',schema_blocked:true}];
    const blocked=hasCandidate(records[1]);packet.review_states=keepStates;records[1].candidate_labels='Example Corporation';
    return {plain,blocked};})()`);
  assert.deepEqual(blockedAccept,{plain:false,blocked:true},'only a schema-blocked target may ACCEPT an empty candidate');
  // A documented absence is a candidate only where the field may be absent: the portal refuses
  // an absence on a never_absent field, so the page names that before Save.
  for (const presence of ['schema_documented_absence','not_applicable']) {
    const absence=await evaluate(`(()=>{const r=records[1], keep={...r};r.candidate_labels=null;r.candidate_presence='${presence}';
      r.absence_policy='absent_ok';const allowed=hasCandidate(r);r.absence_policy='never_absent';const refused=hasCandidate(r);
      Object.keys(r).forEach((k)=>{if(!(k in keep))delete r[k];});Object.assign(r,keep);return {allowed,refused};})()`);
    assert.deepEqual(absence,{allowed:true,refused:false},presence+' is a candidate only on a field that may be absent');
  }
  // A fully decided batch: the jump stays put and says why.
  const decidedJump=await evaluate(`(()=>{const keep=decisions.get('SYNTH-002\\nentity_name');decisions.set('SYNTH-002\\nentity_name',{...keep,decision:'REJECT'});$('batch-jump').value='9a';$('batch-jump').dispatchEvent(new Event('change'));const m=$('message').textContent;decisions.set('SYNTH-002\\nentity_name',keep);return m;})()`);
  assert.match(decidedJump,/Batch "9a" has no pending targets \(1 of 1 decided\)/);
  check('empty ACCEPT refused; decided batch jump explains itself');
  // The run log is a polite live region: a repeated poll adds nothing, a moved tail adds only its new lines.
  const logProbe=await evaluate(`(async()=>{const el=$('launch-log');const tick=()=>new Promise((r)=>setTimeout(r,0));
    const added=[];const mo=new MutationObserver((ms)=>{for(const m of ms)for(const n of m.addedNodes)added.push(n.textContent);});
    renderLaunchLog([]);mo.observe(el,{childList:true,characterData:true,subtree:true});
    renderLaunchLog(['a','b']);await tick();const first=added.splice(0);
    renderLaunchLog(['a','b']);await tick();const unchanged=added.splice(0);
    renderLaunchLog(['b','c','d']);await tick();const moved=added.splice(0);
    const text=el.textContent;renderLaunchLog(['x']);await tick();const replaced=added.splice(0);
    mo.disconnect();renderLaunchLog([]);return {first,unchanged,moved,text,replaced};})()`);
  assert.deepEqual(logProbe,{first:['a\n','b\n'],unchanged:[],moved:['c\n','d\n'],text:'b\nc\nd\n',replaced:['x\n']});
  check('run log appends only new lines');
  // Autosave: complete decisions reach the server without the Save click, so a crash or
  // restart cannot strand reviewed work inside this tab.
  failSave=false; // the 409 rehearsal above left the mock rejecting writes
  await evaluate(`autosaveEnabled=true`);
  const postsBefore=posts.length;
  await input('notes','Autosave probe note.');
  await waitFor(`$('message').textContent.includes('Auto-saved at')`);
  assert.ok(posts.length>postsBefore,'a decision was posted without clicking Save');
  assert.equal(posts.at(-1).slim,true,'autosave uses the slim response');
  assert.equal(await evaluate(`dirty`),false,'the applied autosave clears the dirty flag');
  assert.match(await evaluate(`$('target-status').textContent`),/auto-saved/);
  await evaluate(`autosaveEnabled=false`);
  check('autosave persists complete decisions without Save');
  // A reviewer can type while a manual Save is in flight; the response must not erase it.
  await evaluate(`showTab('review');window.originalRequest=request;window.releaseReviewSave=null;
    request=async(url,body)=>{const snapshot=body?clone(body):body;
      if(url==='/api/reviews') await new Promise(resolve=>window.releaseReviewSave=resolve);
      return window.originalRequest(url,snapshot);};`);
  await input('notes','Submitted before response.');
  await evaluate(`$('save').click()`);
  await waitFor(`!!window.releaseReviewSave`);
  await input('notes','Newer edit while saving.');
  await evaluate(`window.releaseReviewSave()`);
  await waitFor(`!busy`);
  assert.equal(await evaluate(`$('notes').value`),'Newer edit while saving.');
  assert.equal(await evaluate(`decision().reviewer_notes`),'Newer edit while saving.');
  assert.equal(await evaluate(`dirty`),true,'newer work remains unsaved, never falsely durable');
  assert.match(await evaluate(`$('review-progress-text').textContent`),/1 local drafts/,
    'progress distinguishes an unsaved edit from the saved review count');
  assert.match(await evaluate(`$('journal').textContent`),/Updated Reviewer notes/,
    'the journal describes the actual edit rather than an unexplained ACCEPT to ACCEPT');
  await evaluate(`request=window.originalRequest`);
  check('manual save response preserves newer edits');
  // Launch panel: shown because the server says launch is enabled.
  await waitFor(`!$('launch-panel').hidden && $('launch-target').options.length===3`);
  assert.deepEqual(await evaluate(`[...document.querySelectorAll('#launch-target optgroup')].map(g=>g.label)`),['Campaign','Public trial']);
  assert.equal(await evaluate(`$('launch-key').type`),'password');assert.equal(await evaluate(`$('launch-key').autocomplete`),'off');
  await evaluate(`$('launch-target').value='campaign:1.1';$('launch-target').dispatchEvent(new Event('change'));`);
  assert.match(await evaluate(`$('launch-info').textContent`),/Qualification \u2014 re-labels gold documents to score models/);
  assert.equal(await evaluate(`$('launch-cap').value`),'0.30');
  await evaluate(`$('launch-target').value='trial:correspondence';$('launch-target').dispatchEvent(new Event('change'));`);
  assert.match(await evaluate(`$('launch-info').textContent`),/Labeling \u2014 documents that need labels/);
  assert.equal(await evaluate(`$('launch-trial-opts').hidden`),false);
  const mixedInfo=await evaluate(`$('launch-info').textContent`);
  assert.match(mixedInfo,/model-a off, model-b low/);assert.match(mixedInfo,/DeepSeek runs at reasoning off/);assert.doesNotMatch(mixedInfo,/\[object Object\]/);
  assert.equal(await evaluate(`$('launch-start').disabled`),true);
  // A failing preflight is loud, and the key is sent once, then wiped and never stored.
  await input('launch-initials','x');await input('launch-key',SECRET);
  await evaluate(`$('launch-preflight').click()`);await waitFor(`document.querySelector('#launch-checklist .check.fail')`);
  assert.equal(launch.preflights[0].api_key,SECRET);assert.equal(launch.preflights[0].target,'trial:correspondence');
  assert.equal(launch.preflights[0].documents,2);
  assert.equal(await evaluate(`$('launch-key').value`),'','key field is cleared after the call');
  assert.match(await evaluate(`$('launch-checklist').textContent`),/FAIL.*Operator initials.*bad initials.*Fix: enter 2-6 capital letters/s);
  assert.match(await evaluate(`$('launch-checklist').textContent`),/WARN.*Route not pinged/s);assert.match(await evaluate(`$('launch-checklist').textContent`),/SKIP.*HF checkpoint/s);
  assert.equal(await evaluate(`$('launch-start').disabled`),true);
  assert.equal(await evaluate(`JSON.stringify([localStorage,sessionStorage]).includes('BROWSER-SECRET')`),false,'key never reaches web storage');
  assert.equal(await evaluate(`document.documentElement.outerHTML.includes('BROWSER-SECRET')`),false);
  await screenshot('06-launch-preflight-fail');
  // Fix the initials: all checks pass, Launch opens, and changing an input closes it again.
  await input('launch-initials','AB');
  await evaluate(`$('launch-preflight').click()`);await waitFor(`$('launch-projection').textContent.includes('about $0.0123')`);
  assert.equal(launch.preflights[1].api_key,undefined);
  assert.equal(await evaluate(`$('launch-start').disabled`),false);
  await input('launch-cap','0.20');assert.equal(await evaluate(`$('launch-start').disabled`),true);
  await input('launch-cap','0.25');await evaluate(`$('launch-preflight').click()`);await waitFor(`!$('launch-start').disabled`);
  await screenshot('07-launch-preflight-pass');
  // Launch asks for the cap again; a wrong answer is refused by the server and shown loudly.
  await evaluate(`window.prompt=()=>'0.20';$('launch-start').click()`);await waitFor(`$('launch-message').textContent.includes('Not started (409)')`);
  assert.match(await evaluate(`$('launch-checklist').textContent`),/Typed confirmation matches the cap.*type the cap again/s);
  await evaluate(`$('launch-preflight').click()`);await waitFor(`!$('launch-start').disabled`);
  const readsBefore=launch.reloads;
  await evaluate(`window.prompt=()=>'0.25';$('launch-start').click()`);await waitFor(`$('launch-status').textContent.startsWith('running')`);
  assert.equal(launch.starts.at(-1).confirm,'0.25');assert.equal(launch.starts.at(-1).api_key,undefined);
  await waitFor(`$('launch-status').textContent.startsWith('succeeded')`);
  assert.match(await evaluate(`$('launch-status').textContent`),/spent \$0\.0012.*7a\/7a-review-data\.json/);
  assert.match(await evaluate(`$('launch-log').textContent`),/1 call done/);
  await waitFor(`!busy`);
  assert.ok(launch.reloads>readsBefore,'a finished run reloads the batches');
  assert.equal(await evaluate(`JSON.stringify([localStorage,sessionStorage]).includes('BROWSER-SECRET')`),false);
  await screenshot('08-launch-finished');
  const resumeCases=await evaluate(`(()=>{
    const oldRecords=records,oldDecisions=decisions,oldPacket=packet,oldCurrent=current;
    const a={...records[0],document_id:'RESUME-A'},b={...records[1],document_id:'RESUME-B'};
    const done={...blank(a),decision:'ACCEPT',reviewer_initials:'AB',updated_at:now()};
    records=[b,a];decisions=new Map([[KEY(a),done],[KEY(b),blank(b)]]);
    packet={...packet,saved_decisions:[done]};
    resumeReview({document_id:b.document_id,field:b.field});
    const reordered=current===0;
    resumeReview({document_id:a.document_id,field:a.field});
    const skipsSaved=current===0;
    decisions.set(KEY(a),{...done,decision:'CORRECT',corrected_labels_json:'"unfinished"'});
    resumeReview({document_id:a.document_id,field:a.field});
    const keepsDraft=current===1;
    decisions.set(KEY(a),done);
    packet.saved_decisions.push({...blank(b),decision:'REJECT',reviewer_initials:'AB',updated_at:now()});
    decisions.set(KEY(b),packet.saved_decisions[1]);
    resumeReview({document_id:a.document_id,field:a.field});
    const allReviewed=current===1;
    records=oldRecords;decisions=oldDecisions;packet=oldPacket;current=oldCurrent;render();persist();
    return {reordered,skipsSaved,keepsDraft,allReviewed};
  })()`);
  assert.deepEqual(resumeCases,{reordered:true,skipsSaved:true,keepsDraft:true,allReviewed:true});
  check('resume identities survive reorder, unfinished drafts and completed queues');
  const granular=await evaluate(`(()=>{
    const oldRecords=records,oldDecisions=decisions,oldPacket=packet,oldCurrent=current,oldHistory=history,oldDirty=dirty;
    const a={...records[1],document_id:'FIELD-REVIEW',field:'entity_name'};
    const b={...a,field:'jurisdiction',candidate_labels:'Delaware'};
    records=[a,b];packet={...packet,saved_decisions:[],review_states:[]};
    decisions=new Map(records.map(r=>[KEY(r),blank(r)]));history=[];current=0;render();
    document.querySelector('[data-outcome="ACCEPT"]').click();
    const isolated=decisions.get(KEY(a)).decision==='ACCEPT'&&decisions.get(KEY(b)).decision==='NOT_REVIEWED';
    const draft=$('field-outcome').textContent.includes('Draft — Approved (not saved)');
    $('document-fields').querySelectorAll('button')[1].click();
    document.querySelector('[data-outcome="NEEDS_SOURCE"]').click();
    const deferred=current===1&&$('field-outcome').textContent.includes('Deferred');
    packet.saved_decisions=[clone(decisions.get(KEY(a)))];
    const saved=fieldOutcome(a)==='Approved — saved locally';
    packet.review_states=[{document_id:a.document_id,field:a.field,status:'reviewed_needs_schema'}];
    const blocked=fieldOutcome(a).includes('schema approval still required');
    records=oldRecords;decisions=oldDecisions;packet=oldPacket;current=oldCurrent;history=oldHistory;dirty=oldDirty;
    render();persist();return {isolated,draft,deferred,saved,blocked};
  })()`);
  assert.deepEqual(granular,{isolated:true,draft:true,deferred:true,saved:true,blocked:true});
  check('granular field outcomes distinguish drafts, saved approval and schema blockers');
  const pickerSafe=await evaluate(`(()=>{
    const oldCurrent=current,oldState=itemState,oldDecisions=decisions;
    decisions=new Map(decisions);current=0;itemState=new Map();
    const d={...blank(records[0]),decision:'CORRECT',corrected_labels_json:'["previously edited entity"]'};
    decisions.set(KEY(records[0]),d);renderTarget();
    const safe=$('item-picker').textContent.includes('Saved correction preserved')
      &&$('item-picker').querySelectorAll('button,input').length===0
      &&$('correction').value===d.corrected_labels_json;
    decisions=oldDecisions;itemState=oldState;current=oldCurrent;render();persist();return safe;
  })()`);
  assert.ok(pickerSafe,'reopening an edited array never offers a picker that can revert saved text');
  check('unreconciled saved array correction cannot be overwritten by picker');
  // Approving a correction no longer demands hand-written JSON: the displayed value is
  // prefilled, and plain approval keeps the editor out of the way entirely.
  await evaluate(`showTab('review');$('target').value='1';$('target').dispatchEvent(new Event('change'));`);
  await evaluate(`document.querySelector('[data-outcome="CORRECT"]').click()`);
  assert.equal(JSON.parse(await evaluate(`$('correction').value`)),'Example Corporation','CORRECT prefills the displayed value');
  assert.equal(await evaluate(`$('correction-editor').hidden`),false);
  await evaluate(`document.querySelector('[data-outcome="ACCEPT"]').click()`);
  assert.equal(await evaluate(`$('correction-editor').hidden`),true,'ACCEPT needs no replacement JSON');
  assert.match(await evaluate(`$('decision-help').textContent`),/No replacement JSON is needed/);
  check('CORRECT prefills the displayed value; ACCEPT needs no JSON');
  // Campaign tracker counters follow the current session instead of only the server snapshot.
  await input('initials','AB');
  assert.match(await evaluate(`$('summary').textContent`),/live: .*saved reviews.*drafts awaiting save/,
    'tracker reflects live review state');
  check('campaign tracker updates live with review progress');
  // Exercise a real partial autosave through the form and HTTP route, not applySave directly.
  failSave=false;
  await evaluate(`showTab('review');autosaveEnabled=false;$('target').value='1';$('target').dispatchEvent(new Event('change'));`);
  await input('decision','CORRECT');await input('correction','not JSON yet');await input('initials','');
  await evaluate(`$('target').value='0';$('target').dispatchEvent(new Event('change'));autosaveEnabled=true;`);
  await input('decision','ACCEPT');await input('initials','AB');
  const partialPostsBefore=posts.length;
  await evaluate(`message('Waiting for partial autosave')`);
  await input('notes','Partial autosave form exercise.');
  await waitFor(`$('message').textContent.includes('Auto-saved at')&& !busy`);
  assert.ok(posts.length>partialPostsBefore);
  assert.ok(!posts.at(-1).decisions.some(d=>d.document_id==='SYNTH-002'&&d.decision==='CORRECT'),
    'invalid correction is excluded from the posted decisions');
  await evaluate(`autosaveEnabled=false;$('target').value='1';$('target').dispatchEvent(new Event('change'));`);
  const partialSaveOutcome=await evaluate(`dirty&&$('decision').value==='CORRECT'&&$('correction').value==='not JSON yet'
    &&$('target-status').textContent.includes('autosaving')&&$('review-progress-text').textContent.includes('1 local drafts')
    &&$('checkpoint').disabled&&!$('review-progress-text').hidden`);
  assert.equal(partialSaveOutcome,true,'the real save path preserves the draft and visibly warns that it is unsaved');
  // Fixed leg-2 task score; unlike checks.length this denominator never grows with features.
  const uxTasks=await evaluate(`(()=>{
    const oldRecords=records, oldDecisions=decisions, oldHistory=history, oldCurrent=current;
    const oldPacket=packet, oldDirty=dirty;
    const a={...records[0],document_id:'UX-A',field:'sender',batch:'alpha',chunk:''};
    const b={...records[0],document_id:'UX-B',field:'intent',batch:'beta',chunk:''};
    const c={...records[0],document_id:'UX-C',field:'recipient',batch:'alpha',chunk:''};
    records=[a,b,c]; decisions=new Map(records.map(r=>[KEY(r),blank(r)])); history=[];current=0;
    $('target').textContent='';render();
    const groups=[...$('target').querySelectorAll('optgroup')].map(g=>({id:g.dataset.gid,values:[...g.querySelectorAll('option')].map(o=>o.value)}));
    const consolidated=JSON.stringify(groups)===JSON.stringify([{id:'alpha',values:['0','2']},{id:'beta',values:['1']}]);
    let search=false, empty=false;
    if ($('target-search')){
      $('target-search').value='ux-b intent';$('target-search').dispatchEvent(new Event('input'));
      search=[...$('target').options].length===1&&$('target').options[0].value==='1';
      const before=current;
      $('target-search').value='no-such-review-target';$('target-search').dispatchEvent(new Event('input'));
      empty=$('target').options.length===0&&current===before&&!$('target-search-status').hidden
        &&$('target-search-status').textContent.includes('No matching targets.')
        &&$('target-search-status').textContent.includes('Clear the search');
      $('target-search').value='';$('target-search').dispatchEvent(new Event('input'));
    }
    records=oldRecords;decisions=oldDecisions;history=oldHistory;current=oldCurrent;packet=oldPacket;dirty=oldDirty;
    $('target').textContent='';render();persist();
    return {find_target:search,empty_search_preserves_position:empty,consolidated_batches:consolidated};
  })()`);
  uxTasks.partial_save_preserves_unsaved_work=partialSaveOutcome;
  const uxScore=Object.values(uxTasks).filter(Boolean).length;
  fs.writeFileSync(path.join(out,'ux-tasks.json'),JSON.stringify({score:uxScore,total:4,tasks:uxTasks},null,2));
  console.log('UX_TASK_SCORE '+uxScore+'/4');
  if (uxScore===4){
    const preserved=await evaluate(`(()=>{
      const oldPacket=packet,oldDecisions=decisions,oldHistory=history,oldDirty=dirty;
      const a=records[0], b=records[1];
      const done={...blank(a),decision:'ACCEPT',reviewer_initials:'AB',updated_at:now()};
      const prior={...blank(b),decision:'ACCEPT',reviewer_initials:'AB',updated_at:now()};
      const unfinished={...prior,decision:'CORRECT',corrected_labels_json:'not JSON yet'};
      decisions=new Map(records.map(r=>[KEY(r),blank(r)]));
      decisions.set(KEY(a),done);decisions.set(KEY(b),unfinished);
      history=[{document_id:b.document_id,field:b.field,after:unfinished}];dirty=true;
      applySave({data:{saved_decisions:[done,prior],saved_history:[]}},true,[done]);
      const ok=dirty&&decisions.get(KEY(b)).corrected_labels_json==='not JSON yet'&&history.length===1;
      packet=oldPacket;decisions=oldDecisions;history=oldHistory;dirty=oldDirty;persist();render();
      return ok;
    })()`);
    assert.ok(preserved,'a partial autosave cannot overwrite an excluded draft with its older server decision or discard its history');
  }
  await evaluate(`showTab('review')`);
  await screenshot('09-review-ux-final');
  // A11y pass: when AXE_PATH is set, the served /axe.js (vendored axe-core) scans the live
  // document; the committed run stays offline and only the a11y invariants below execute.
  if (process.env.AXE_PATH){
    const ax=await evaluate(`new Promise((resolve)=>{
      const s=document.createElement('script'); s.src='/axe.js';
      s.onload=()=>axe.run(document,{runOnly:{type:'tag',values:['wcag2a','wcag2aa','best-practice']}})
        .then((r)=>resolve(JSON.stringify({violations:r.violations.map((v)=>v.id+' x'+v.nodes.length+(v.nodes[0]&&v.nodes[0].target?' @'+v.nodes[0].target.join(' '):'')),passes:r.passes.length,incomplete:r.incomplete.length})))
        .catch((e)=>resolve(JSON.stringify({violations:['axe-error: '+e.message]})));
      s.onerror=()=>resolve(JSON.stringify({violations:['axe-load-error']}));
      document.head.append(s);
    })`);
    fs.writeFileSync(path.join(out,'axe.json'),ax);
    console.log('AXE '+ax);
    assert.deepEqual(JSON.parse(ax).violations,[]);
  }
  assert.deepEqual(errors,[]);
  fs.writeFileSync(path.join(out,'submitted-review.json'),JSON.stringify(posts[0],null,2));
  fs.writeFileSync(path.join(out,'results.json'),JSON.stringify({passed:true,saves,checkpoints,journal_events:posts[0].history.length,checks,console_exceptions:errors},null,2));
  console.log('PASS: integrated synthetic review browser smoke; evidence '+out);
} finally {ws?.close();chrome.kill();server.close();}
