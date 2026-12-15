const assert=require('node:assert/strict');
const vm=require('node:vm');
const html=require('node:fs').readFileSync('docs/friday-next/index.html','utf8');
const render=html.slice(html.indexOf('function renderR12ExecutedLane('),html.indexOf('function renderR12Optimization('));
const node=(tag,text)=>({tag,text,children:[],append(...nodes){this.children.push(...nodes)}});
const box=node('div');
box.replaceChildren=()=>{box.children=[]};
const run=lane=>{
  vm.runInNewContext(render+';renderR12ExecutedLane(lane)',{lane,el:()=>box,node,analyticsCard:node});
  return JSON.stringify(box);
};
const fixture={state:'DRAFTS_READY',day:'2026-12-14',final_media:'UNVERIFIED',stages:[
  {stage:'technical',owner:'Iron Man',state:'REVIEW_REQUIRED',evidence:{output:{required:['Check narration']}}},
  {stage:'distribution',owner:'Hawkeye',state:'DRAFT_READY',evidence:{output:{gate:'Owner approval required'}}}
]};
fixture.stages.push({stage:'strategy',state:'COMPLETE',evidence:{output:{hook_review:[
  {channel:'youtube',format:'short',episode:'ep01',candidate_for_retest:'question',action:'Review retention'}
]}}});
const result=run(fixture);
assert.match(result,/Candidate for retest: question/);
assert.match(result,/Review retention/);
assert.match(result,/Release checks · 2026-12-14/);
assert.match(result,/Iron Man · technical · REVIEW_REQUIRED/);
assert.match(result,/Required: Check narration/);
assert.match(result,/Owner approval required/);
assert.doesNotMatch(result,/button/);
const uncertain=run({state:'RUNNING_OR_UNCERTAIN'});
assert.match(uncertain,/Do not replay/);
assert.doesNotMatch(uncertain,/Check narration/);
assert.match(run({state:'EVIDENCE_REJECTED'}),/stage dependencies/);
assert.match(run(null),/No verified stage records/);

// The daily draft freezes on Dec 20. Later measured checkpoints still belong in the campaign view.
const optimization=html.slice(html.indexOf('function renderR12Optimization('),html.indexOf("el('r12PostForm').onsubmit"));
const campaign={hook_review:[{channel:'YouTube',format:'SHORT',episode:'ep01',candidate_for_retest:null,
  action:'Keep both hooks in review.',paired_posts:{FAILURE_FIRST:3},median_views_24h_72h:{FAILURE_FIRST:[12,40]}}]};
vm.runInNewContext(render+optimization+';renderR12Optimization(null,campaign)',{campaign,el:()=>box,node,analyticsCard:node});
assert.match(JSON.stringify(box),/Current campaign hook review/);
assert.match(JSON.stringify(box),/No clear candidate/);
assert.match(JSON.stringify(box),/3 matched posts · median views at 24h and 72h: 12 \/ 40/);
const publisher=report=>{
  box.replaceChildren();
  vm.runInNewContext(render+';renderPublisherCommentary(box,report)',{box,report,node,URL});
  return JSON.stringify(box);
};
const article={type:'publisher_commentary',source:'Last Week in AWS',title:'Example',url:'https://www.lastweekinaws.com/blog/example/'};
assert.match(publisher({publisher_commentary:[article]}),/noopener noreferrer/);
for(const url of ['https://example.org/blog/a','https://u@www.lastweekinaws.com/blog/b','https://www.lastweekinaws.com/blog/../private','https://www.lastweekinaws.com/blog/a?b=c']){
  assert.doesNotMatch(publisher({publisher_commentary:[{...article,url}]}),/href/);
}
assert.match(publisher({publisher_commentary:[]}),/feed unavailable/);
assert.match(publisher({publisher_commentary:[],coverage:{'publisher:Last Week in AWS':'OK'}}),/No matching/);
assert.doesNotMatch(publisher({}),/commentary/);

const media=html.slice(html.indexOf('function mediaControls('),html.indexOf('async function refreshNickFury('));
const downloads=[];
const context={node,access:'current',ssoExpiry:Date.now()+60000,Blob,localMediaDownload:(blob,file)=>downloads.push({blob,file})};
vm.runInNewContext(media,context);
const draft={channel:'YouTube',title:'Example',copy:'Private caption',cards:Array(4).fill('Check workload ownership'),
  narration:Array(4).fill('Review workload ownership before making any changes.'),visual_brief:'Diagram',extra:'unrelated'};
const stale={day:'2026-12-14',tasks:[{stage:'quality',quality_review:{channels:[{channel:'YouTube',outcome:'PASS'}]}}]};
const exportControl=(d,plan)=>context.mediaControls(d,plan).children.find(n=>n.text==='Download private narration draft');
const button=(quality,d=draft)=>exportControl(d,{...stale,channel_readiness:{channels:{[d.channel]:{technical_review:quality}}}});
assert.equal(exportControl(draft,stale),undefined);
assert.equal(exportControl(draft,{...stale,channel_readiness:{channels:{Instagram:{technical_review:'PASS'}}}}),undefined);
assert.equal(button('UNVERIFIED'),undefined);
assert.equal(button('REVISE'),undefined);
assert.equal(button('PASS',{...draft,channel:'LinkedIn'}),undefined);
button('PASS',{...draft,narration:[]}).onclick();
for(const line of ['too short','word '.repeat(36),'one two three four five six\n','one two three four five '+'x'.repeat(300)]){
  button('PASS',{...draft,narration:Array(4).fill(line)}).onclick();
}
button('PASS',{...draft,cards:Array(4).fill('word '.repeat(16))}).onclick();
const download=button('PASS');
context.access='other';download.onclick();
context.access='current';context.ssoExpiry=0;download.onclick();
assert.equal(downloads.length,0);
context.ssoExpiry=Date.now()+60000;download.onclick();
assert.equal(downloads.length,1);
assert.equal(downloads[0].file,'launchlayer-2026-12-14-youtube-draft.json');
const {extra,...expected}=draft;
downloads[0].blob.text().then(raw=>assert.deepEqual(JSON.parse(raw),expected));
