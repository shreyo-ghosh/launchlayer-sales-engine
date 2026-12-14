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
