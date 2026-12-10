// Mock FRIDAY backend for dashboard tests. Mirrors the exact request field
// sets enforced by friday-next/chat.py and nick-fury/manager.py, keeps
// preview -> commit revision/digest state, and can force 409 stale previews.
// Loaded by tests/friday_dashboard.cjs (Node) and tests/friday_serve.py (browser).
(function(root){
'use strict';
const CONFIG={
 domain:'https://launchlayer-friday-197517025619.auth.ap-south-1.amazoncognito.com',
 client_id:'6bdf9208s7ck2oefk0uben2qoc',
 endpoint:'https://p42hd7ku10.execute-api.ap-south-1.amazonaws.com/chat'
};
const FURY=CONFIG.endpoint.replace(/\/chat$/,'/nick-fury');
const CURRENCIES=['INR','USD','GBP','EUR'];
const RUBRIC=['specificity','curiosity','visible_proof','truthfulness','audience_fit'];
const FACTORS=['buying_intent','service_fit','decision_maker','urgency','commercial_potential','company_verified'];
const HEX64=/^[0-9a-f]{64}$/;
function hex(seed){let out='',h=2166136261;for(let i=0;out.length<64;i++){h^=(seed.charCodeAt(i%Math.max(1,seed.length))||0)+i;h=Math.imul(h,16777619)>>>0;out+=h.toString(16).padStart(8,'0')}return out.slice(0,64)}
function stable(v){if(Array.isArray(v))return '['+v.map(stable).join(',')+']';if(v&&typeof v==='object')return '{'+Object.keys(v).sort().map(k=>JSON.stringify(k)+':'+stable(v[k])).join(',')+'}';return JSON.stringify(v)}
const digestOf=v=>hex(stable(v));
function b64url(s){const b=typeof Buffer!=='undefined'?Buffer.from(s,'utf8').toString('base64'):btoa(unescape(encodeURIComponent(s)));return b.replace(/\+/g,'-').replace(/\//g,'_').replace(/=+$/,'')}
function idToken(claims){return b64url(JSON.stringify({alg:'RS256',kid:'mock'}))+'.'+b64url(JSON.stringify(claims))+'.mock-signature'}
function istParts(ms){const d=new Date(ms+19800000);return {date:d.toISOString().slice(0,10),time:d.toISOString().slice(11,19)}}
function iso(ms){const p=istParts(ms);return p.date+'T'+p.time+'+05:30'}
function day(ms){return istParts(ms).date}
const sameKeys=(body,keys)=>{const a=Object.keys(body).sort(),b=[...keys].sort();return a.length===b.length&&a.every((k,i)=>k===b[i])};
const subset=(body,req,opt)=>req.every(k=>k in body)&&Object.keys(body).every(k=>req.includes(k)||opt.includes(k));
const money=v=>typeof v==='string'&&/^[0-9]{1,12}(?:\.[0-9]{1,2})?$/.test(v);
const note=v=>typeof v==='string'&&v.trim().length>=12&&v.trim().length<=500;
function isoTz(v){return typeof v==='string'&&/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?([+-]\d{2}:\d{2}|Z)$/.test(v)&&!isNaN(Date.parse(v))}
function dateWithin(v,now,days){if(typeof v!=='string'||!/^\d{4}-\d{2}-\d{2}$/.test(v))return false;const today=day(now);const max=day(now+days*86400000);return v>=today&&v<=max}

function monetization(snaps,cash){
 const pct=(v,t)=>v==null||t<=0?null:Math.round(Math.min(100,v/t*100)*10)/10;
 const yt=snaps.YouTube||{},subs=yt.subscribers_or_followers,wh=yt.watch_hours_365d,sv=yt.shorts_views_90d,up=yt.uploads_90d;
 const t2w=pct(wh,4000),t2s=pct(sv,10000000);
 const ig=snaps.Instagram||{},reach=ig.reach,saves=ig.saves,shares=ig.shares;
 const ssr=[reach,saves,shares].every(Number.isInteger)&&reach>0?Math.round((saves+shares)/reach*10000)/100:null;
 const li=snaps.LinkedIn||{};
 return {
  YouTube:{observed_at:yt.observed_at??null,subscribers:subs??null,uploads_90d:up??null,watch_hours_365d:wh??null,shorts_views_90d:sv??null,
   ypp_tier1_fan_funding:{subs_pct:pct(subs,500),uploads_pct:pct(up,3),watch_hours_pct:pct(wh,3000),shorts_views_pct:pct(sv,3000000),eligible:!!(subs>=500&&up>=3&&(wh>=3000||sv>=3000000))},
   ypp_tier2_adsense:{subs_pct:pct(subs,1000),watch_hours_pct:t2w,shorts_views_pct:t2s,eligible:!!(subs>=1000&&(wh>=4000||sv>=10000000))},
   recommended_path:(t2w||0)>=(t2s||0)?'LONG_FORM_WATCH_HOURS':'SHORTS_VIEWS',stayed_to_watch_pct:yt.stayed_to_watch_pct??null,avg_viewed_pct:yt.avg_viewed_pct??null,
   r10_target_gap:{stayed_to_watch_initial_50:yt.stayed_to_watch_pct!=null?Math.round((50-yt.stayed_to_watch_pct)*10)/10:null,avg_viewed_85:yt.avg_viewed_pct!=null?Math.round((85-yt.avg_viewed_pct)*10)/10:null},
   active_streams:yt.monetized_streams||[],source:yt.channel?(yt.source||'manual'):null,fields_from_manual:yt.fields_from_manual||[]},
  Instagram:{observed_at:ig.observed_at??null,followers:ig.subscribers_or_followers??null,creator_10k_pct:pct(ig.subscribers_or_followers,10000),reach:reach??null,saves:saves??null,shares:shares??null,save_share_rate_pct:ssr,viral_benchmark_3pct_met:ssr!=null&&ssr>=3,qualified_inquiries:ig.qualified_inquiries??null,active_streams:ig.monetized_streams||[],source:ig.channel?(ig.source||'manual'):null,fields_from_manual:ig.fields_from_manual||[]},
  LinkedIn:{observed_at:li.observed_at??null,followers:li.subscribers_or_followers??null,reach:li.reach??null,saves:li.saves??null,shares:li.shares??null,qualified_inquiries:li.qualified_inquiries??null,day1_monetization_ready:true,verified_cash:cash,active_streams:li.monetized_streams||[],source:li.channel?(li.source||'manual'):null,fields_from_manual:li.fields_from_manual||[]}
 };
}

function createMock(opts={}){
 const now=opts.now||Date.now();
 const today=day(now);
 const ago=h=>iso(now-h*3600000);
 const calls=[],violations=[];
 const st={forceStale:new Set(),fail:new Set(),empty:!!opts.empty,fresh:!!opts.fresh};
 const ids={s1:hex('s1'),s2:hex('s2'),s3:hex('s3'),s4:hex('s4'),s5:hex('s5'),l1:hex('l1'),l2:hex('l2'),l3:hex('l3'),c1:hex('c1'),c2:hex('c2'),d1:hex('d1'),d2:hex('d2'),d3:hex('d3'),d4:hex('d4'),fp:hex('linkedin-fp'),fail:hex('failure'),review:hex('review')};
 const chat={revision:4,messages:[
  {role:'user',content:'Daily briefing'},
  {role:'assistant',content:'Daily workflow for '+today+': 5/8 accepted assignments; 1 overdue.\nVision observation: closed-won deals in last 30 days: 1. Cash received and qualified leads are unknown.'}]};
 const sales={revision:12,items:[
  {id:ids.s1,status:'DRAFT',created_at:ago(3),provenance:'OWNER_ENTERED_SOURCE_UNVERIFIED',payload:{source:'https://news.ycombinator.com/item?id=41234567',channel:'PUBLIC_RESPONSE',recipient:'',subject:'Re: Need help cutting our EKS bill',body:'Hi, I saw your request for help with EKS costs. LaunchLayer provides Cloud and DevOps services. Would you like to discuss scope?'}},
  {id:ids.s2,status:'APPROVED_MANUAL_RESPONSE',created_at:ago(40),decided_at:ago(39),provenance:'OWNER_ENTERED_SOURCE_UNVERIFIED',payload:{source:'https://news.ycombinator.com/item?id=41230001',channel:'PUBLIC_RESPONSE',recipient:'',subject:'Re: Terraform drift across 40 accounts',body:'Happy to share how we handle drift detection.'},qualification:{score:85,factors:{buying_intent:true,service_fit:true,decision_maker:true,urgency:false,commercial_potential:true,company_verified:true},note:'CTO confirmed budget on the thread',observed_at:ago(30)},pipeline:{stage:'CONTACTED',note:'Replied on the public thread with a short checklist',follow_up:today,observed_at:ago(20),history:[{stage:'QUALIFIED'},{stage:'CONTACTED'}]}},
  {id:ids.s3,status:'APPROVED_MANUAL_RESPONSE',created_at:ago(30),decided_at:ago(29),provenance:'OWNER_ENTERED_SOURCE_UNVERIFIED',payload:{source:'https://www.linkedin.com/posts/acme-cloud_finops-activity-7212345678901234567-abcd',channel:'PUBLIC_RESPONSE',recipient:'',subject:'Re: Who audits AWS spend for agencies?',body:'We run bounded white-label cost assessments.'}},
  {id:ids.s4,status:'APPROVED_PENDING_ELIGIBILITY',created_at:ago(6),decided_at:ago(5),decided_by:'admin@launchlayer.in',provenance:'OWNER_ENTERED_SOURCE_UNVERIFIED',payload:{source:'nativecrm:contact:'+hex('contact:cto@globex.com'),channel:'EMAIL_DRAFT',recipient:'cto@globex.com',subject:'Your AWS cost review proposal',body:'Hi Hank, following up on our call with the proposal outline.'}},
  {id:ids.s5,status:'REJECTED',created_at:ago(47),decided_at:ago(46),provenance:'OWNER_ENTERED_SOURCE_UNVERIFIED',payload:{source:'https://news.ycombinator.com/item?id=41200000',channel:'PUBLIC_RESPONSE',recipient:'',subject:'Re: Free help wanted',body:'Not a fit.'}}
 ]};
 const leads={revision:3,items:{
  [ids.l1]:{domain:'acme-cloud.io',source_url:'https://news.ycombinator.com/item?id=41234567',observed_at:ago(10),intent_kind:'EXPLICIT_REQUEST',score:92,next_action:'VERIFY_PUBLIC_REQUEST',state:'REVIEW_REQUIRED',permission:'UNKNOWN'},
  [ids.l2]:{domain:'brightpath.dev',source_url:'https://www.find-tender.service.gov.uk/Notice/012345-2026',observed_at:ago(30),intent_kind:'FIT_HYPOTHESIS',score:74,next_action:'VERIFY_TENDER_ELIGIBILITY',state:'REVIEW_REQUIRED',permission:'UNKNOWN'},
  [ids.l3]:{domain:'northwind.co',source_url:'https://dev.to/northwind/our-cloud-bill-doubled',observed_at:ago(200),intent_kind:'FIT_HYPOTHESIS',score:55,next_action:'RESEARCH_ACCOUNT_FIT',state:'REVIEW_REQUIRED',permission:'UNKNOWN'}}};
 const crm={revision:st.fresh?0:7,companies:st.fresh?{}:{[ids.c1]:{name:'Acme Cloud',domain:'acme-cloud.io'},[ids.c2]:{name:'Globex',domain:'globex.com'}},
  deals:{[ids.d1]:{company_id:ids.c1,name:'Acme · AWS cost assessment',stage:'QUALIFIED',currency:'INR',amount:'150000',closed_at:null,campaign:'r5-cost-assessment',source_id:'x',source:'OWNER_REVIEWED'},
         [ids.d2]:{company_id:ids.c2,name:'Globex · FinOps retainer',stage:'PROPOSAL',currency:'USD',amount:'4000',closed_at:null,campaign:'',source_id:'y',source:'OWNER_REVIEWED'},
         [ids.d3]:{company_id:ids.c2,name:'Globex · Terraform clean-up',stage:'WON',currency:'INR',amount:'90000',closed_at:ago(240),campaign:'',source_id:'z',source:'OWNER_REVIEWED'},
         [ids.d4]:{company_id:ids.c1,name:'Acme · Kubernetes review',stage:'DISCOVERY',currency:'INR',amount:null,closed_at:null,campaign:'',source_id:'w',source:'OWNER_REVIEWED'}}};
 Object.assign(crm.deals,opts.extraDeals||{});
 if(st.fresh)crm.deals={};
 const receipts={revision:2,items:{'INV-1001':{receipt_id:'INV-1001',deal_id:ids.d3,amount:'45000',currency:'INR',received_at:ago(200),evidence_sha256:hex('ev1'),verified:true}}};
 const growth={snapRev:5,snaps:{
  YouTube:{channel:'YouTube',observed_at:ago(50),subscribers_or_followers:312,uploads_90d:9,watch_hours_365d:1240,shorts_views_90d:180000,stayed_to_watch_pct:41.5,avg_viewed_pct:62,monetized_streams:[]},
  Instagram:{channel:'Instagram',observed_at:ago(50),subscribers_or_followers:1830,reach:25400,saves:410,shares:380,qualified_inquiries:2,monetized_streams:[]},
  LinkedIn:{channel:'LinkedIn',observed_at:ago(50),subscribers_or_followers:940,reach:12000,saves:120,shares:64,qualified_inquiries:3,monetized_streams:['service_pilot']}},
  packs:{[hex('pack1')]:{pack_id:hex('pack1'),created_at:ago(30),topic:'NAT gateway bill shock',offer_tag:'r5-cost-assessment',winning_hook:'Your NAT gateway is quietly billing you ₹40k a month',hook_score:19,publish_authorized:false,assets:[{channel:'LinkedIn',format:'authority_post',title:'NAT gateway bill shock — diagnostic teardown'},{channel:'YouTube',format:'long_form_8_12m_ypp',title:'NAT gateway bill shock: Real AWS Lab Teardown'},{channel:'Instagram',format:'reel_dm_funnel_15_25s',dm_keyword:'NAT'}]}},
  assets:Object.fromEntries([['asset1','YouTube','video'],['asset2','LinkedIn','text'],['asset3','LinkedIn','text']].map(([n,ch,kind])=>{const fp=hex(n);return [fp,assetRecord({fingerprint:fp,channel:ch,kind,thor_score:97,thor_opening_scores:{specificity:4,curiosity:4,visible_proof:4,truthfulness:4,audience_fit:3}},ago(40))]}))};
 const cash=()=>{const t={};for(const r of Object.values(receipts.items))t[r.currency]=String((Number(t[r.currency]||0)+Number(r.amount)));return Object.keys(t).length?Object.fromEntries(Object.entries(t).sort()):null};
 function assetRecord(b,at){
  const r={fingerprint:b.fingerprint,channel:b.channel,kind:b.kind,rights_clear:true,technical_review:b.fingerprint,owner_approval:b.fingerprint,approved_at:at};
  if(b.kind==='video')Object.assign(r,{thor_final_review:b.fingerprint,thor_score:b.thor_score,thor_opening_review:{fingerprint:b.fingerprint,reviewer:'THOR',stage:'FINAL_MEDIA',critical_defects:false,scores:b.thor_opening_scores}});
  return r;
 }
 function pepperAssetOk(a){
  if(!a||typeof a!=='object'||!HEX64.test(a.fingerprint)||!['LinkedIn','Instagram','YouTube'].includes(a.channel)||!['text','video'].includes(a.kind)||(a.kind==='text'&&a.channel!=='LinkedIn')||a.rights_clear!==true||a.technical_review!==a.fingerprint||a.owner_approval!==a.fingerprint)return false;
  if(a.kind==='video'){const o=a.thor_opening_review;if(a.thor_final_review!==a.fingerprint||!Number.isInteger(a.thor_score)||a.thor_score<95||a.thor_score>100||!o||o.fingerprint!==a.fingerprint||o.reviewer!=='THOR'||o.stage!=='FINAL_MEDIA'||o.critical_defects!==false||!o.scores||!sameKeys(o.scores,RUBRIC)||RUBRIC.reduce((s,k)=>s+o.scores[k],0)<18)return false}
  return true;
 }
 const pepper={budget:!!opts.pepperBudget,synced:opts.pepperSynced?Object.values(growth.assets):null,reserved:{}};
 const fury={approval:'AWAITING_OWNER',recovery:{state:'RETRY_AVAILABLE',day:today,failure_sha256:ids.fail,http_status:503,reason:'Gemini quota exhausted at 07:10'}};
 function salesSummary(){
  const it=sales.items,active=it.filter(x=>!x.stop&&x.pipeline&&!['DISQUALIFIED','WON','LOST'].includes(x.pipeline.stage)&&x.pipeline.follow_up);
  const due=active.filter(x=>x.pipeline.follow_up<=today);
  const s={followups_due:due.length,followup_ids:due.map(x=>x.id),stopped:it.filter(x=>x.stop).length,scored:it.filter(x=>x.qualification).length,crm_linked_owner_reported:it.filter(x=>x.crm_link).length,scope:'Owner-reported review records, not verified CRM or mailbox events'};
  for(const k of ['DRAFT','APPROVED_MANUAL_RESPONSE','APPROVED_PENDING_ELIGIBILITY','REJECTED'])s[k]=it.filter(x=>x.status===k).length;
  for(const k of ['QUALIFIED','DISQUALIFIED','CONTACTED','REPLIED','DISCOVERY_BOOKED','PROPOSAL','WON','LOST'])s['pipeline_'+k]=it.filter(x=>x.pipeline?.stage===k).length;
  return s;
 }
 const salesReply=()=>({items:st.empty?[]:sales.items,revision:sales.revision,summary:salesSummary(),sending_enabled:false});
 const ok=b=>({status:200,body:b});
 const bad=(msg)=>{violations.push(msg);return {status:400,body:{error:msg}}};
 const stale=(action,msg)=>{if(st.forceStale.has(action)){st.forceStale.delete(action);return {status:409,body:{error:msg||'Exact current preview required'}}}return null};
 const opsPosts=[
  {channel:'LinkedIn',state:'published',at:ago(30),title:'Why your NAT gateway bill doubled',group:'li-1',campaign:'ll-li-2026-12-08',latest:{impressions:1840,clicks:62,comments:7,qualified:1,bookings:0,wins:0,captured:ago(4)},next_test:'Try a carousel with the cost breakdown first.',checkpoints:{24:'recorded',72:'pending'}},
  {channel:'LinkedIn',state:'queued',at:iso(now+10*3600000),title:'Terraform drift: a 5-minute check',group:'li-2'},
  {channel:'YouTube',state:'published',at:ago(60),title:'EKS cost teardown',group:'yt-1',latest:{views:930,likes:41,comments:5,subscribers:6,shares:3,qualified:0,bookings:0,wins:0,watch_seconds:51200,captured:ago(5)}},
  {channel:'Instagram',state:'published',at:ago(20),title:'3 signs your AWS bill is leaking',group:'ig-1',latest:{views:4100,likes:220,comments:18,saves:96,shares:40,qualified:1,bookings:0,wins:0,captured:ago(3)}}];
 const team=[['Nick Fury','Social media manager and orchestrator','Choose daily objectives and verify results.'],['Black Widow','Buyer and market research','Find evidence-backed buyer problems.'],['Doctor Strange','Marketing strategy','Select buyer, offer, channel and experiment.'],['Spider-Man','Content creator','Create original, practical content.'],['Iron Man','Technical and editorial quality','Verify claims, sources and release readiness.'],['Hawkeye','Publishing and audience growth','Verify delivery and distribution.'],['Captain America','Community and engagement','Review inbound questions and buying intent.'],['Vision','Sales attribution and learning','Link inquiries, bookings and wins to evidence.']];
 const draftsToday=[
  {channel:'LinkedIn',title:'The ₹40k NAT gateway line item',copy:'Most agencies never look at NAT gateway data processing charges. Here is a 5-minute check.',cards:[],narration:[],visual_brief:'Bill screenshot with the line item highlighted.'},
  {channel:'YouTube',title:'NAT gateway teardown',copy:'Short: the hidden NAT bill.',cards:['Your NAT bill is leaking','Check data processing GB','Move S3 traffic to a gateway endpoint','Verify next day'],narration:['Hook','Symptom','Fix','Proof'],visual_brief:'Vertical, terminal close-ups.'}];
 function furyPlan(){
  const stages=[['research','Black Widow','COMPLETE'],['strategy','Doctor Strange','COMPLETE'],['content','Spider-Man','COMPLETE'],['quality','Iron Man','COMPLETE'],['approval','Business owner','WAITING'],['publication','Hawkeye','WAITING'],['engagement','Captain America','COMPLETE'],['attribution','Vision','RUNNING']];
  const tasks=stages.map(([stage,owner,status],i)=>({stage,owner,status,assignment_id:today+':'+stage,start:String(7+i).padStart(2,'0')+':00',deadline:String(8+i).padStart(2,'0')+':30',overdue:stage==='attribution',blocker:stage==='attribution'?'Waiting for CRM sync':null}));
  tasks[0].result={report:{observed_at:ago(14),window_days:7,discussions:[{title:'Ask HN: How do you keep AWS costs down?',source:'Hacker News',posted:ago(30),points:120,comments:88,url:'https://news.ycombinator.com/item?id=41234000'}],official_updates:[],buyer_candidates:[],coverage:{hn:'OK',devto:'OK',aws:'OK'},ranking:'Ranked by recency and buyer intent.'}};
  tasks[1].result={brief:{selected_signal:{title:'AWS cost pressure in agencies',topic:'NAT gateway costs'},strategy_mode:'NOVA_HYBRID',rationale:'High intent topic',audience:'Agency CTOs',offer:'Cloud cost assessment',campaign_objective:'Book 2 discovery calls',problem_hypothesis:'Hidden data-processing charges',creative_direction:'Show the bill',cta:'Book a review',experiment:{hypothesis:'Bill screenshots beat diagrams'},measurement:{primary:'Bookings',windows_hours:[24,72],available_observations:3,used_observations:[1,2]},channels:{LinkedIn:{format:'post',direction:'Lead with the bill'}},limitations:['Small sample']}};
  tasks[2].result={drafts:draftsToday,evidence:{model:'Gemini 2.5 Flash'}};
  tasks[3].result={review:{outcome:'PASS',scope:'Technical claims checked against AWS docs.',channels:[{channel:'LinkedIn',outcome:'PASS',issues:[],checks:[{draft_quote:'NAT gateway data processing charges',source_quote:'You are charged for each GB processed',source_url:'https://docs.aws.amazon.com/vpc/latest/userguide/nat-gateway-pricing.html'}]},{channel:'YouTube',outcome:'PASS',issues:[],checks:[]}],limitations:'Media not reviewed.'}};
  return {day:today,updated:ago(1),objective:'Turn NAT-gateway cost pain into 2 discovery calls.',summary:{complete:5,total:8,overdue:1},tasks,
   escalations:[{owner:'Vision',reason:'CRM sync is late; attribution may be incomplete.'}],
   channel_readiness:{scope:'LinkedIn text can be approved and submitted independently. Other channels require reviewed final media.',channels:{LinkedIn:{technical_review:'PASS',approval:fury.approval,publication:'NOT_VERIFIED',media_required:false,fingerprint:ids.fp},Instagram:{technical_review:'UNVERIFIED',approval:'GLOBAL_GATE_UNCHANGED',publication:'NOT_VERIFIED',media_required:true},YouTube:{technical_review:'PASS',approval:'GLOBAL_GATE_UNCHANGED',publication:'NOT_VERIFIED',media_required:true}}},
   revision_readiness:{state:'REVISION_REQUIRED',review_sha256:ids.review,automatic_revision_enabled:false,scope:'One owner-confirmed same-day revision; no approval or publication carried forward.'},
   content_recovery:fury.recovery,
   diagnostics:[{day:today,agent:'Spider-Man',status:'COMPLETE'},{day:today,agent:'Vision',status:'BLOCKED',failure_stage:'crm_sync',http_status:504,reason:'Timeout'}],
   editorial_calendar:{state:'PROPOSED',scope:'Planning only.',days:[{day:today,formats:['LinkedIn post','Instagram Reel']}]},
   social_analytics:{day:today,observed:2,checkpoints:[{slot:'0700',state:'OBSERVED',observed_at:ago(17),channels:{LinkedIn:{state:'OBSERVED',account:{followers:940},posts:[{id:'p1',title:'NAT post',metrics:{impressions:1840}}],comparison:null}}}]},
   buyer_discovery:{status:'COMPLETE',report:{observed_at:ago(12),coverage:{hn:'OK',tenders:'OK'},candidates:[{topic:'Kubernetes cost optimisation',reference:'HN 41239999',request_excerpt:'Looking for a contractor to cut our EKS bill by 30%.',posted:ago(20),qualification:'Explicit request; budget unknown',url:'https://news.ycombinator.com/item?id=41239999',priority:{score:81}}],procurement_coverage:'OK',procurement_candidates:[{title:'Cloud hosting optimisation framework',request_excerpt:'Public sector cloud cost review.',deadline:day(now+20*86400000),qualification:'UK supplier eligibility required',url:'https://www.find-tender.service.gov.uk/Notice/054321-2026'}]}},
   hawkeye:{status:{status:'OBSERVED',observed_at:ago(2),legacy_publisher_disabled:true,channels:{LinkedIn:{connection_status:'CONNECTED',token_status:'VALID',remaining_monthly:28,quota_scope:'app',media_status:'TEXT_ONLY'}}},linkedin:opts.delivery||{status:'NOT_SUBMITTED'}},
   pepper_marketing:pepperPlan()};
 }
 function pepperPlan(){
  const queue={LinkedIn:{connection:'HEALTHY',remaining_monthly:28,provider_queue_state:'OBSERVED',scheduled_7d:1,next_scheduled:iso(now+20*3600000),drafts:0,failed:0,uncertain:0},
   Instagram:{connection:'RECONNECT',remaining_monthly:null,provider_queue_state:'OBSERVED',scheduled_7d:0,next_scheduled:null,drafts:1,failed:1,uncertain:0},
   YouTube:{connection:'HEALTHY',remaining_monthly:null,provider_queue_state:'UNAVAILABLE',scheduled_7d:null,next_scheduled:null,drafts:null,failed:null,uncertain:null}};
  const channels={},cands={};
  for(const [ch,q] of Object.entries(queue)){
   const ready=(pepper.synced||[]).filter(a=>a.channel===ch&&!pepper.reserved[a.fingerprint]);let policy,work;
   if(q.provider_queue_state!=='OBSERVED'){policy={action:'RECONCILE',reason:'inventory unknown'};work=['RECONCILE_QUEUE_AND_LEDGER']}
   else if(q.connection!=='HEALTHY'){policy={action:'HOLD_CHANNEL',reason:'connection unavailable'};work=['RESTORE_CONNECTION']}
   else if(!pepper.budget){policy={action:'HOLD_CHANNEL',reason:'budget unverified'};work=['VERIFY_CAPACITY']}
   else if(!pepper.synced){policy={action:'RECONCILE',reason:'usage ledger unknown'};work=['RECONCILE_APPROVED_ASSET_LEDGER']}
   else if(Object.values(pepper.reserved).includes(ch)){policy={action:'BUFFERED',reason:'next slot covered'};work=['BUFFERED']}
   else if(ready.length){policy={action:'PROPOSE_RESERVATION',fingerprint:ready[0].fingerprint,kind:ready[0].kind};work=['PROPOSE_RESERVATION'];cands[ch]=ready[0].fingerprint}
   else{policy={action:'BUILD_BUFFER',reason:'no approved unused asset'};work=['REQUEST_EXACT_OWNER_APPROVAL']}
   channels[ch]={...q,technical_review:'PASS',approval:'GLOBAL_GATE_UNCHANGED',approved_buffer_days:pepper.synced?ready.length:null,work_requests:work,final_media_verified:ch==='LinkedIn',policy};
  }
  return {owner:'Pepper Potts',state:'READ_ONLY_REVIEW',observed_at:ago(1),preflight_observed_at:ago(2),channels,budget_verified:pepper.budget,inventory_complete:false,publication_authorized:false,provider_queue_observed:true,
   approved_asset_ledger_verified:!!pepper.synced,used_ledger_verified:true,approved_asset_count:(pepper.synced||[]).length,reservation_candidates:cands,scope:'Read-only reserve review. Nothing is published.',next_dependency:pepper.budget?'Reserve an approved asset for the next open slot.':'Record a fresh budget check.'};
 }
 function executive(){
  return {day:today,status:'OBSERVED',observed_at:iso(now),scope:'Ledger observations only; no live provider or infrastructure health checks. No external execution.',
   agents:furyPlan().tasks.map(t=>({agent:t.owner,stage:t.stage,status:t.status,overdue:t.overdue,blocker:t.blocker,completed_at:t.status==='COMPLETE'?ago(3):null})),
   workflow:{complete:5,total:8,overdue:1,updated:ago(1)},research:{discussions:4,buyer_candidates:2,queries_available:3,queries_total:3},
   campaign:{topic:'NAT gateway costs',audience:'Agency CTOs',offer:'Cloud cost assessment',objective:'Book 2 discovery calls'},drafts:{count:2,channels:['LinkedIn','YouTube']},review:{outcome:'PASS'},
   engagement:{observed_at:ago(6),buyer_candidates:2,review_queue:3,qualified_leads:null,coverage:{LinkedIn:'OBSERVED',YouTube:'OBSERVED'}},
   vision:{day:today,observed_at:ago(8),ledger_state:'OBSERVED',calendar_state:'OBSERVED',crm_state:'OBSERVED',crm_source:'NativeCRM',active_events:2,matched_bookings:1,closed_won_deals:1,matched_wins:1,attributed_deal_value:{INR:'90000'},matched_deals_missing_value:0,campaigns:3,matured_observations:4,qualified_leads:null,cash_received:null},
   distribution:{observed_at:ago(2),legacy_publisher_disabled:true,channels:{LinkedIn:{connection_status:'CONNECTED',token_status:'VALID',remaining_monthly:28,quota_scope:'app',media_status:'TEXT_ONLY'}},linkedin_delivery:'NOT_SUBMITTED'}};
 }
 const furyHandlers={
  nick_fury_status(b){if(!sameKeys(b,['action']))return bad('nick_fury_status fields');if(st.fresh)return ok({status:'NOT_RUN',day:today});return ok({status:'MANAGED',plan:furyPlan()})},
  nick_fury_sync_approved_assets(b){if(!sameKeys(b,['action','assets','confirm'])||b.confirm!==true||!Array.isArray(b.assets))return bad('sync fields');if(!b.assets.every(pepperAssetOk))return bad('sync asset schema');
   pepper.synced=b.assets.map(a=>({...a}));const by={};for(const ch of ['LinkedIn','Instagram','YouTube'])by[ch]=b.assets.filter(a=>a.channel===ch).length;return ok({status:'SYNCED',day:today,count:b.assets.length,by_channel:by,assets_sha256:hex(JSON.stringify(b.assets)),publication_authorized:false})},
  nick_fury_record_budget_check(b){if(!sameKeys(b,['action','budget_ok','source','spend_note','observed_at','confirm'])||b.confirm!==true||typeof b.budget_ok!=='boolean'||typeof b.source!=='string'||b.source.length<2||b.source.length>120||typeof b.spend_note!=='string'||b.spend_note.length<2||b.spend_note.length>240||!isoTz(b.observed_at))return bad('budget fields');
   const age=now-Date.parse(b.observed_at);if(!(age>=0&&age<=86400000))return bad('budget observed_at window');pepper.budget=b.budget_ok;return ok({status:'RECORDED',day:today,budget_ok:b.budget_ok,observed_at:b.observed_at,publication_authorized:false})},
  nick_fury_reserve_asset(b){if(!sameKeys(b,['action','day','channel','fingerprint','confirm'])||b.confirm!==true||b.day!==today||!['LinkedIn','Instagram','YouTube'].includes(b.channel)||!HEX64.test(b.fingerprint))return bad('reserve fields');
   const pol=pepperPlan().channels[b.channel].policy;if(pol.action!=='PROPOSE_RESERVATION'||pol.fingerprint!==b.fingerprint)return {status:409,body:{error:'Pepper policy does not propose reservation for this asset',policy:pol,publication_authorized:false}};
   pepper.reserved[b.fingerprint]=b.channel;return ok({status:'RESERVED',day:today,channel:b.channel,fingerprint:b.fingerprint,kind:pol.kind,reservation_key:hex('res:'+b.fingerprint),publication_authorized:false,send_authorized:false})},
  nick_fury_provider_probe(b){if(!sameKeys(b,['action','group'])||!['commercial','content'].includes(b.group))return bad('probe fields');
   return ok({observed_at:iso(now),checks:b.group==='commercial'?{HubSpot:{state:'OK',scopes:'crm.objects.deals.read'},Calendly:{state:'OK',events:2}}:{Gemini:{state:'OK',model:'gemini-2.5-flash'}}})},
  nick_fury_recover_content(b){if(!sameKeys(b,['action','day','failure_sha256','confirm_free_tier'])||b.day!==today||b.confirm_free_tier!==true||!HEX64.test(b.failure_sha256))return bad('recover fields');
   if(b.failure_sha256!==fury.recovery.failure_sha256)return {status:409,body:{error:'Failure changed or retry unavailable; refresh'}};fury.recovery={state:'ATTEMPT_USED',result_status:'RUNNING'};return {status:202,body:{status:'ACCEPTED',day:today}}},
  nick_fury_editorial_revision(b){if(!sameKeys(b,['action','day','review_sha256','confirm_free_tier'])||b.day!==today||b.confirm_free_tier!==true||!HEX64.test(b.review_sha256))return bad('revision fields');return {status:202,body:{status:'REVISION_REQUESTED'}}},
  nick_fury_approve_channel(b){if(!sameKeys(b,['action','day','channel','fingerprint','confirm'])||b.day!==today||b.channel!=='LinkedIn'||b.confirm!==true||b.fingerprint!==ids.fp)return bad('approve fields');fury.approval='APPROVED';return ok({status:'APPROVED',fingerprint:ids.fp,published:false})},
  nick_fury_publish_channel(b){if(!sameKeys(b,['action','day','channel','fingerprint','confirm'])||b.day!==today||b.channel!=='LinkedIn'||b.confirm!==true||b.fingerprint!==ids.fp)return bad('publish fields');if(fury.approval!=='APPROVED')return {status:409,body:{error:'Current reviewed channel or approval unavailable; refresh'}};return {status:202,body:{status:'SUBMITTED_FOR_EXECUTION',published:false}}}
 };
 const salesCommon=b=>{if(b.revision!==sales.revision)return {status:409,body:{error:'Review queue changed; reload'}};return null};
 const findSales=id=>sales.items.find(x=>x.id===id);
 const handlers={
  status(b){if(!sameKeys(b,['action']))return bad('status fields');if(st.fresh)return {status:502,body:{error:'FRIDAY is unavailable; no automatic retry'}};return ok({status:'MANAGED',posts:opsPosts,team,orders:[{id:'o1',agent:'Vision',channel:'LinkedIn',status:'done',message:'Weekly attribution check',created:ago(26),outcome:'1 tagged win'}],journal:'Daily review: LinkedIn post performed above median; YouTube retention below target.',sales:'1 closed-won deal (INR 90,000) in the last 30 days.',budget:'AWS month-to-date ₹212 of ₹300 objective.',calendar:'2 discovery calls booked this week.'})},
  history(b){if(!sameKeys(b,['action']))return bad('history fields');return ok({messages:chat.messages,revision:chat.revision})},
  ask(b){if(!sameKeys(b,['action','message','revision'])||typeof b.message!=='string'||!b.message.trim()||b.message.length>3000)return bad('ask fields');if(b.revision!==chat.revision)return {status:409,body:{error:'Conversation changed; reload'}};
   chat.messages=[...chat.messages,{role:'user',content:b.message.trim()},{role:'assistant',content:'Here is what I can see: 2 open deals, 3 leads waiting for review and 1 follow-up due today.'}];chat.revision++;return ok({messages:chat.messages,revision:chat.revision})},
  clear(b){if(!sameKeys(b,['action','confirm'])||b.confirm!==true)return bad('clear fields');chat.messages=[];chat.revision++;return ok({messages:[],revision:chat.revision})},
  spiderman_status(b){if(!sameKeys(b,['action']))return bad('spiderman fields');return ok({status:'COMPLETE',day:today,model:'Gemini',drafts:draftsToday})},
  executive_status(b){if(!sameKeys(b,['action']))return bad('executive fields');return ok(executive())},
  native_crm_status(b){if(!sameKeys(b,['action']))return bad('crm status fields');if(!crm.revision)return ok({state:'NOT_MIGRATED'});if(st.fresh)return ok({state:'OBSERVED',counts:{companies:0,contacts:0,deals:Object.keys(crm.deals).length,activities:0},stages:{},outbound:0,inbound:0,cash_received:null,scope:'Native CRM records.'});return ok({state:'OBSERVED',counts:{companies:2,contacts:3,deals:3,activities:12},stages:{QUALIFIED:1,DISCOVERY:0,PROPOSAL:1,WON:1,LOST:0},outbound:8,inbound:4,cash_received:null,scope:'Native CRM records; imported records are not evidence of actual cash received.'})},
  native_crm_runtime_status(b){if(!sameKeys(b,['action']))return bad('runtime fields');return ok({day:today,owner_principal:'user#mock-subject',crm_state:'OBSERVED',slots:[{slot:'08:00',state:'OBSERVED',sent:0,uncertain:0,drafts:2,public_reviews:1,gmail_sync:'OK',followup_reviews:1},{slot:'12:00',state:'OBSERVED',sent:0,uncertain:0,drafts:1,public_reviews:0,gmail_sync:'OK',followup_reviews:0},{slot:'16:00',state:'NOT_OBSERVED'},{slot:'19:00',state:'NOT_OBSERVED'}],scope:'Private worker observations; not proof of delivery or cash'})},
  native_crm_list(b){if(!sameKeys(b,['action']))return bad('crm list fields');return ok({state:crm.revision?'OBSERVED':'NOT_MIGRATED',revision:crm.revision,companies:Object.entries(crm.companies).map(([id,c])=>({id,name:c.name,domain:c.domain})),deals:st.empty?[]:Object.entries(crm.deals).map(([id,d])=>({id,...d}))})},
  native_crm_import_preview(b){if(!sameKeys(b,['action','manifest'])||!b.manifest||typeof b.manifest!=='object'||!sameKeys(b.manifest,['source','companies','contacts','deals','activities'])||!['HUBSPOT_EXPORT','OWNER_REVIEWED','HUBSPOT_GMAIL_RECONCILED'].includes(b.manifest.source))return bad('crm import preview fields');const empty=!b.manifest.companies.length&&!b.manifest.deals.length;return ok({state:'PREVIEW',revision:crm.revision,digest:digestOf({m:b.manifest,r:crm.revision}),counts:empty?{companies:Object.keys(crm.companies).length,contacts:0,deals:Object.keys(crm.deals).length,activities:0}:{companies:3,contacts:4,deals:3,activities:12},added:empty?{companies:0,contacts:0,deals:0,activities:0}:{companies:1,contacts:1,deals:0,activities:0},permission_inferred:false})},
  native_crm_import_commit(b){if(!sameKeys(b,['action','manifest','revision','digest','confirm'])||b.confirm!==true)return bad('crm import commit fields');const s=stale('native_crm_import_commit');if(s)return s;if(b.revision!==crm.revision||b.digest!==digestOf({m:b.manifest,r:crm.revision}))return {status:409,body:{error:'Exact current preview and confirmation required'}};crm.revision++;return ok({state:'IMPORTED',counts:{companies:3,contacts:4,deals:3,activities:12},revision:crm.revision,permission_inferred:false})},
  native_crm_deal_create(b){if(!crm.revision)return {status:409,body:{error:'Import CRM first'}};if(!sameKeys(b,['action','revision','confirm','company_id','name','currency','amount','campaign'])||b.confirm!==true||!crm.companies[b.company_id]||typeof b.name!=='string'||!b.name.trim()||typeof b.campaign!=='string'||(b.campaign&&!/^[a-z0-9-]{1,80}$/.test(b.campaign))||(b.amount!==null&&(!money(b.amount)||!CURRENCIES.includes(b.currency)))||typeof b.currency!=='string'||b.currency.length>3)return bad('deal create fields');
   if(b.revision!==crm.revision)return {status:409,body:{error:'Current revision and confirmation required'}};const id=hex('deal:'+b.name);crm.deals[id]={company_id:b.company_id,name:b.name.trim(),stage:'QUALIFIED',currency:b.currency,amount:b.amount,closed_at:null,campaign:b.campaign};crm.revision++;return ok({state:'RECORDED',revision:crm.revision,cash_received:null})},
  native_crm_deal_stage(b){if(!crm.revision)return {status:409,body:{error:'Import CRM first'}};if(!subset(b,['action','revision','confirm','id','stage','note'],['amount','campaign'])||b.confirm!==true||!note(b.note))return bad('deal stage fields');const d=crm.deals[b.id];const tr={QUALIFIED:['DISCOVERY','LOST'],DISCOVERY:['PROPOSAL','LOST'],PROPOSAL:['WON','LOST']};if(!d||!(tr[d.stage]||[]).includes(b.stage))return bad('deal stage transition');
   if('amount' in b&&b.amount!==null&&(!/^[A-Z]{3}$/.test(d.currency||'')||!money(String(b.amount))))return bad('invalid amount');if('campaign' in b&&(typeof b.campaign!=='string'||(b.campaign&&!/^[a-z0-9-]{1,80}$/.test(b.campaign))))return bad('campaign');
   if(b.revision!==crm.revision)return {status:409,body:{error:'Current revision and confirmation required'}};if('amount' in b)d.amount=b.amount===null?null:String(b.amount);if('campaign' in b)d.campaign=b.campaign||null;d.stage=b.stage;crm.revision++;return ok({state:'RECORDED',revision:crm.revision,cash_received:null})},
  sales_read(b){if(!sameKeys(b,['action']))return bad('sales_read fields');return ok(salesReply())},
  sales_create(b){if(!sameKeys(b,['action','revision','payload'])||!b.payload||!sameKeys(b.payload,['source','channel','recipient','subject','body'])||Object.values(b.payload).some(v=>typeof v!=='string'))return bad('sales_create fields');
   const p=b.payload;if(!['PUBLIC_RESPONSE','TENDER_REVIEW','EMAIL_DRAFT'].includes(p.channel)||!p.subject.trim()||p.subject.length>160||/[\r\n]/.test(p.subject)||!p.body.trim()||p.body.length>3000||(p.channel==='EMAIL_DRAFT')!==!!p.recipient)return bad('sales_create values');
   const s=salesCommon(b);if(s)return s;sales.items.push({id:hex('new:'+p.subject),status:'DRAFT',created_at:iso(now),payload:p,provenance:'OWNER_ENTERED_SOURCE_UNVERIFIED'});sales.revision++;return ok(salesReply())},
  sales_decide(b){if(!sameKeys(b,['action','revision','id','decision','confirm'])||b.confirm!==true||!['APPROVE','REJECT'].includes(b.decision)||!HEX64.test(b.id))return bad('sales_decide fields');const s=salesCommon(b);if(s)return s;const it=findSales(b.id);if(!it||it.status!=='DRAFT')return {status:409,body:{error:'Exact pending draft required'}};
   it.status=b.decision==='REJECT'?'REJECTED':it.payload.channel==='EMAIL_DRAFT'?'APPROVED_PENDING_ELIGIBILITY':'APPROVED_MANUAL_RESPONSE';it.decided_at=iso(now);it.decided_by='admin@launchlayer.in';sales.revision++;return ok(salesReply())},
  sales_authorize_send(b){if(!sameKeys(b,['action','revision','id','confirm'])||b.confirm!==true||!HEX64.test(b.id))return bad('authorize fields');const s=salesCommon(b);if(s)return s;const it=findSales(b.id);if(!it||it.status!=='APPROVED_PENDING_ELIGIBILITY'||it.send_authorized_at)return {status:409,body:{error:'Approved exact native email required'}};it.send_authorized_at=iso(now);sales.revision++;return ok(salesReply())},
  sales_track(b){if(!sameKeys(b,['action','revision','id','stage','note','follow_up','confirm'])||b.confirm!==true||!HEX64.test(b.id)||!note(b.note)||typeof b.follow_up!=='string')return bad('sales_track fields');const terminal=['DISQUALIFIED','WON','LOST'].includes(b.stage);if(terminal?b.follow_up!=='':!dateWithin(b.follow_up,now,90))return bad('sales_track follow_up');
   const s=salesCommon(b);if(s)return s;const it=findSales(b.id);const tr={'':['QUALIFIED','DISQUALIFIED'],QUALIFIED:['CONTACTED','DISQUALIFIED'],CONTACTED:['REPLIED','LOST'],REPLIED:['DISCOVERY_BOOKED','LOST'],DISCOVERY_BOOKED:['PROPOSAL','LOST'],PROPOSAL:['WON','LOST']};if(!it||!(tr[it.pipeline?.stage||'']||[]).includes(b.stage))return bad('sales_track transition');
   it.pipeline={stage:b.stage,note:b.note.trim(),follow_up:b.follow_up||null,history:[...(it.pipeline?.history||[]),{stage:b.stage}]};sales.revision++;return ok(salesReply())},
  sales_archive(b){if(!sameKeys(b,['action','revision','id','confirm'])||b.confirm!==true||!HEX64.test(b.id))return bad('archive fields');const s=salesCommon(b);if(s)return s;const it=findSales(b.id);if(!it||!(it.stop||it.status==='REJECTED'||['DISQUALIFIED','WON','LOST'].includes(it.pipeline?.stage)))return {status:409,body:{error:'Only closed or stopped reviews may be archived'}};sales.items=sales.items.filter(x=>x!==it);sales.revision++;return ok(salesReply())},
  sales_score(b){if(!sameKeys(b,['action','revision','id','note','confirm','factors'])||b.confirm!==true||!note(b.note)||!b.factors||!sameKeys(b.factors,FACTORS)||Object.values(b.factors).some(v=>v!==null&&typeof v!=='boolean'))return bad('sales_score fields');const s=salesCommon(b);if(s)return s;const it=findSales(b.id);
   const w={buying_intent:30,service_fit:25,decision_maker:15,urgency:15,commercial_potential:10,company_verified:5};it.qualification={factors:b.factors,score:FACTORS.reduce((a,k)=>a+(b.factors[k]===true?w[k]:0),0),note:b.note};sales.revision++;return ok(salesReply())},
  sales_followup(b){if(!sameKeys(b,['action','revision','id','note','confirm','follow_up'])||b.confirm!==true||!note(b.note)||!dateWithin(b.follow_up,now,30))return bad('sales_followup fields');const s=salesCommon(b);if(s)return s;const it=findSales(b.id);it.pipeline={...it.pipeline,follow_up:b.follow_up};sales.revision++;return ok(salesReply())},
  sales_stop(b){if(!sameKeys(b,['action','revision','id','note','confirm','reason'])||b.confirm!==true||!note(b.note)||!['OPT_OUT','NOT_INTERESTED','BOUNCE','OWNER_HOLD'].includes(b.reason))return bad('sales_stop fields');const s=salesCommon(b);if(s)return s;const it=findSales(b.id);it.stop={reason:b.reason,note:b.note};sales.revision++;return ok(salesReply())},
  sales_crm_link(b){if(!sameKeys(b,['action','revision','id','note','confirm','contact_id','deal_id'])||b.confirm!==true||!note(b.note)||![b.contact_id,b.deal_id].every(v=>typeof v==='string'&&(!v||/^[1-9][0-9]{0,18}$/.test(v)))||!(b.contact_id||b.deal_id))return bad('sales_crm_link fields');const s=salesCommon(b);if(s)return s;const it=findSales(b.id);it.crm_link={contact_id:b.contact_id||null,deal_id:b.deal_id||null};sales.revision++;return ok(salesReply())},
  r5_business_view(b){if(!sameKeys(b,['action']))return bad('business view fields');
   if(!crm.revision)return ok({state:'NOT_MIGRATED',lead_state:'NOT_OBSERVED',leads:[],deal_actions:[],stages:null,cash_received:null,offer_bookings:null,project_cost_inr:null,budget_target_inr:300,send_authorized:false});
   const stages={};for(const s of ['QUALIFIED','DISCOVERY','PROPOSAL','WON','LOST'])stages[s]={count:0,known_value:{},missing_value:0};const actions=[];
   for(const [id,d] of Object.entries(crm.deals)){const r=stages[d.stage];r.count++;if(money(d.amount))r.known_value[d.currency]=String(Number(r.known_value[d.currency]||0)+Number(d.amount));else r.missing_value++;if(['QUALIFIED','DISCOVERY','PROPOSAL'].includes(d.stage))actions.push({id,name:d.name,stage:d.stage,currency:d.currency})}
   return ok({state:'OBSERVED',lead_state:st.empty?'NOT_OBSERVED':'OBSERVED',leads:st.empty?[]:Object.entries(leads.items).map(([id,v])=>({id,...v})).sort((a,b)=>b.score-a.score),deal_actions:st.empty?[]:actions,stages,cash_received:st.empty?null:cash(),project_cost_inr:null,budget_target_inr:300,send_authorized:false})},
  r5_thor_view(b){if(!sameKeys(b,['action']))return bad('thor fields');return ok({state:'ADVISORY',day:today,registry_state:'OBSERVED',fresh_leads:2,stale_leads:1,open_deals:2,lifetime_wins:1,slots:[{slot:'08:00',state:'OBSERVED',proposal_state:'OBSERVED'},{slot:'12:00',state:'OBSERVED',proposal_state:'NOT_OBSERVED'},{slot:'16:00',state:'NOT_OBSERVED',proposal_state:'NOT_OBSERVED'},{slot:'19:00',state:'NOT_OBSERVED',proposal_state:'NOT_OBSERVED'}],scheduled_discovery:{slot:'08:00',state:'OBSERVED',items:[{topic:'EKS cost help',next_action:'VERIFY_PUBLIC_REQUEST',url:'https://news.ycombinator.com/item?id=41239999'}],send_authorized:false},actions:['Refresh and qualify candidate evidence; do not infer permission.','Review open deal scope, next step and proposal economics.','Reconcile collected cash and project cost from independent evidence.'],cash_received:cash(),project_cost_inr:null,budget_target_inr:300,independent_closures:0,send_authorized:false,scope:'Owner records only. Buyer-source coverage and independent acceptance require separate review.'})},
  r5_leads_preview(b){if(!sameKeys(b,['action','leads'])||!Array.isArray(b.leads)||b.leads.length<1||b.leads.length>50)return bad('leads preview fields');return ok({state:'PREVIEW',revision:leads.revision,digest:digestOf({mode:'import',l:b.leads,r:leads.revision}),added:b.leads.length,refreshed:0,total:Object.keys(leads.items).length+b.leads.length,permission_inferred:false})},
  r5_leads_commit(b){if(!sameKeys(b,['action','leads','revision','digest','confirm'])||b.confirm!==true)return bad('leads commit fields');const s=stale('r5_leads_commit');if(s)return s;if(b.revision!==leads.revision||b.digest!==digestOf({mode:'import',l:b.leads,r:leads.revision}))return {status:409,body:{error:'Exact current preview required'}};leads.revision++;return ok({state:'RECORDED',total:Object.keys(leads.items).length+b.leads.length,permission_inferred:false,sent:0})},
  r5_refresh_preview(b){if(!sameKeys(b,['action','leads'])||!Array.isArray(b.leads))return bad('refresh preview fields');return ok({state:'PREVIEW',revision:leads.revision,digest:digestOf({mode:'refresh',l:b.leads,r:leads.revision}),added:0,refreshed:b.leads.length,total:Object.keys(leads.items).length,permission_inferred:false})},
  r5_refresh_commit(b){if(!sameKeys(b,['action','leads','revision','digest','confirm'])||b.confirm!==true)return bad('refresh commit fields');if(b.revision!==leads.revision||b.digest!==digestOf({mode:'refresh',l:b.leads,r:leads.revision}))return {status:409,body:{error:'Exact current preview required'}};leads.revision++;return ok({state:'RECORDED',total:Object.keys(leads.items).length,permission_inferred:false,sent:0})},
  r5_lead_promote_preview(b){if(!sameKeys(b,['action','lead_id','company_name','deal_name','currency'])||!leads.items[b.lead_id]||!CURRENCIES.includes(b.currency)||typeof b.company_name!=='string'||!b.company_name.trim()||typeof b.deal_name!=='string'||!b.deal_name.trim())return bad('promote preview fields');
   const p={lead_id:b.lead_id,company_name:b.company_name,deal_name:b.deal_name,currency:b.currency,r:crm.revision};return ok({state:'PREVIEW',revision:crm.revision,digest:digestOf(p),company_id:hex('company:'+leads.items[b.lead_id].domain),deal_id:hex('deal:lead:'+b.lead_id),company_exists:leads.items[b.lead_id].domain==='acme-cloud.io',deal_exists:false,permission_inferred:false,send_authorized:false})},
  r5_lead_promote_commit(b){if(!sameKeys(b,['action','lead_id','company_name','deal_name','currency','revision','digest','confirm'])||b.confirm!==true)return bad('promote commit fields');const s=stale('r5_lead_promote_commit');if(s)return s;
   if(b.revision!==crm.revision||b.digest!==digestOf({lead_id:b.lead_id,company_name:b.company_name,deal_name:b.deal_name,currency:b.currency,r:crm.revision}))return {status:409,body:{error:'Exact current preview required'}};const did=hex('deal:lead:'+b.lead_id);crm.deals[did]={company_id:hex('company:x'),name:b.deal_name,stage:'QUALIFIED',currency:b.currency,amount:null};crm.revision++;return ok({state:'PROMOTED',company_id:hex('company:x'),deal_id:did,company_created:true,deal_created:true,permission_inferred:false,send_authorized:false})},
  r5_proposal_preview(b){if(!sameKeys(b,['action','deal_id','scope','deliverables','price','delivery_cost','min_margin_pct','currency'])||!['price','delivery_cost','min_margin_pct'].every(k=>money(b[k]))||typeof b.scope!=='string'||b.scope.trim().length<12||typeof b.deliverables!=='string'||b.deliverables.trim().length<12)return bad('proposal fields');
   const d=crm.deals[b.deal_id];if(!d||!['QUALIFIED','DISCOVERY','PROPOSAL'].includes(d.stage)||d.currency!==b.currency)return bad('proposal deal/currency');const p=Number(b.price),c=Number(b.delivery_cost),m=(p-c)*100/p;
   return ok({state:'PROPOSAL_PREVIEW',deal:d.name,scope:b.scope.trim(),deliverables:b.deliverables.trim(),currency:b.currency,price:b.price,delivery_cost:b.delivery_cost,margin_pct:m.toFixed(2),margin_met:m>=Number(b.min_margin_pct),send_authorized:false,owner_approval_required:true})},
  r5_receipt_preview(b){if(!sameKeys(b,['action','receipt_id','deal_id','amount','currency','received_at','evidence_sha256'])||!crm.deals[b.deal_id]||!CURRENCIES.includes(b.currency)||!money(b.amount)||Number(b.amount)<=0||!isoTz(b.received_at)||Date.parse(b.received_at)>now+60000||!HEX64.test(b.evidence_sha256)||typeof b.receipt_id!=='string'||!b.receipt_id.trim()||b.receipt_id.length>80)return bad('receipt preview fields');
   const item={...b};delete item.action;const updated={...receipts.items,[b.receipt_id]:item};const t={};for(const r of Object.values(updated))t[r.currency]=String(Number(t[r.currency]||0)+Number(r.amount));
   return ok({state:'PREVIEW',revision:receipts.revision,digest:digestOf({item,r:receipts.revision}),duplicate:b.receipt_id in receipts.items,cash_received:t,send_authorized:false})},
  r5_receipt_commit(b){if(!sameKeys(b,['action','receipt_id','deal_id','amount','currency','received_at','evidence_sha256','revision','digest','confirm'])||b.confirm!==true)return bad('receipt commit fields');const s=stale('r5_receipt_commit');if(s)return s;
   const item={receipt_id:b.receipt_id,deal_id:b.deal_id,amount:b.amount,currency:b.currency,received_at:b.received_at,evidence_sha256:b.evidence_sha256};if(b.revision!==receipts.revision||b.digest!==digestOf({item,r:receipts.revision}))return {status:409,body:{error:'Exact current preview required'}};
   receipts.items[b.receipt_id]={...item,verified:true};receipts.revision++;return ok({state:'RECORDED',receipt_count:Object.keys(receipts.items).length,cash_received:cash(),send_authorized:false})},
  r5_growth_view(b){if(!sameKeys(b,['action']))return bad('growth view fields');const assets=Object.values(growth.assets);
   return ok({state:'OBSERVED',monetization:monetization(st.empty?{}:growth.snaps,cash()),approved_reserve:{YouTube:assets.filter(a=>a.channel==='YouTube').length,Instagram:assets.filter(a=>a.channel==='Instagram').length,LinkedIn:assets.filter(a=>a.channel==='LinkedIn').length},pack_count:Object.keys(growth.packs).length,recent_packs:Object.values(growth.packs).slice(-5),send_authorized:false,publish_authorized:false})},
  r5_analytics_view(b){if(!sameKeys(b,['action']))return bad('exact analytics request');return ok(analytics())},
  r5_analytics_refresh(b){if(!sameKeys(b,['action']))return bad('exact analytics request');
   if(analyticsState.refreshedAt)return ok({...analytics(),refresh:{state:'RATE_LIMITED',retry_after_seconds:1500}});
   analyticsState.refreshedAt=now;return ok({...analytics(),refresh:{state:'REFRESHED',retry_after_seconds:1800}})},
  r5_growth_snapshot_preview(b){return snapshot(b,false)},
  r5_growth_snapshot_commit(b){return snapshot(b,true)},
  r5_content_pack_create(b){if(!sameKeys(b,['action','topic','symptom','lab_proof','offer_tag','dm_keyword','hooks']))return bad('pack fields');
   const UNSAFE=/https?:\/\/|www\.|@|[<>#]|\bguarantee(?:d|s)?\b|\d+\s*%|(?:₹|\$|€|£)\s*\d|\bclient\s+(?:saved|result|revenue)\b/i;
   if([b.topic,b.symptom,b.lab_proof,...(Array.isArray(b.hooks)?b.hooks.map(h=>h&&h.text):[])].some(v=>typeof v==='string'&&UNSAFE.test(v)))return bad('unsafe draft text');
   if(typeof b.topic!=='string'||!b.topic.trim()||b.topic.length>100||typeof b.symptom!=='string'||b.symptom.length>240||typeof b.lab_proof!=='string'||b.lab_proof.length>320||!['r5-cost-assessment','r5-partner-pilot'].includes(b.offer_tag)||!/^[A-Z0-9_-]{2,24}$/.test(String(b.dm_keyword).toUpperCase()))return bad('pack values');
   if(!Array.isArray(b.hooks)||b.hooks.length!==5||b.hooks.some(h=>!h||!sameKeys(h,['text','scores'])||typeof h.text!=='string'||h.text.length>220||!h.scores||!sameKeys(h.scores,RUBRIC)||RUBRIC.some(k=>!Number.isInteger(h.scores[k])||h.scores[k]<0||h.scores[k]>4)))return bad('pack hooks');
   const scored=b.hooks.map((h,index)=>{const total=RUBRIC.reduce((a,k)=>a+h.scores[k],0);return {index,text:h.text.trim(),scores:h.scores,total,passed:total>=18}});const best=[...scored].sort((x,y)=>y.total-x.total||x.index-y.index)[0];
   if(!best.passed)return ok({state:'HOLD_HOOK_SCORE',required_min:18,scored_hooks:scored,pack:null,publish_authorized:false});
   const pack={pack_id:hex('pack:'+b.topic),created_at:iso(now),topic:b.topic.trim(),offer_tag:b.offer_tag,winning_hook:best.text,hook_score:best.total,publish_authorized:false,assets:[{channel:'LinkedIn',format:'authority_post',title:b.topic+' — diagnostic teardown',hook:best.text,body:best.text+'\n\nSymptom: '+b.symptom},{channel:'LinkedIn',format:'carousel_6_slide',slides:[best.text,'1. '+b.symptom]},{channel:'YouTube',format:'long_form_8_12m_ypp',title:b.topic+': Real AWS Lab Teardown',chapters:['00:00 Hook']},{channel:'YouTube',format:'short_variant_a_15_25s',timing:{'0_1s':best.text}},{channel:'YouTube',format:'short_variant_b_ab_test',variable:'Opening hook'},{channel:'Instagram',format:'reel_dm_funnel_15_25s',hook:best.text,caption:b.symptom+". Comment '"+b.dm_keyword.toUpperCase()+"'",dm_keyword:b.dm_keyword.toUpperCase()},{channel:'Instagram',format:'story_3_frame_poll',frames:['Poll','Proof','Link']},{channel:'CrossPlatform',format:'lead_magnet_digital_product_bridge',asset_name:b.topic+' Redacted Diagnostic Checklist',monetization_ladder:['Free checklist']}]};
   growth.packs[pack.pack_id]=pack;return ok({state:'PACK_CREATED',scored_hooks:scored,pack,asset_count:pack.assets.length,publish_authorized:false})},
  r5_asset_approve_commit(b){const req=['action','fingerprint','channel','kind','rights_clear','technical_review','owner_approval'],opt=['thor_final_review','thor_score','thor_opening_scores'];
   if(!subset(b,req,opt)||!HEX64.test(b.fingerprint)||!['YouTube','Instagram','LinkedIn'].includes(b.channel)||!['text','video'].includes(b.kind)||(b.kind==='text'&&b.channel!=='LinkedIn')||b.rights_clear!==true||b.technical_review!==b.fingerprint||b.owner_approval!==b.fingerprint)return bad('asset fields');
   if(b.kind==='video'){if(b.thor_final_review!==b.fingerprint||!Number.isInteger(b.thor_score)||b.thor_score<95||b.thor_score>100||!b.thor_opening_scores||!sameKeys(b.thor_opening_scores,RUBRIC)||RUBRIC.reduce((a,k)=>a+b.thor_opening_scores[k],0)<18)return bad('asset video review')}
   else if(opt.some(k=>k in b))return bad('text asset must not carry video review');
   growth.assets[b.fingerprint]=assetRecord(b,iso(now));const all=Object.values(growth.assets).sort((x,y)=>x.fingerprint<y.fingerprint?-1:1);
   return ok({state:'APPROVED_ASSET_RECORDED',fingerprint:b.fingerprint,channel:b.channel,reserve_count:all.filter(a=>a.channel===b.channel).length,publish_authorized:false,pepper_sync:{endpoint:'nick-fury',action:'nick_fury_sync_approved_assets',assets:all,confirm:true,iam_note:'Owner session forwards this exact list; FRIDAY has no Nick Fury invoke permission.'}})}
 };
 const analyticsState={refreshedAt:0};
 function analytics(){
  const off=(label,hint)=>({label,status:'not_connected',metrics:{},fetched_at:null,hint});
  const base={state:'OBSERVED',schema:'analytics-live-v1',generated_at:iso(now),trends:{},publish_authorized:false,send_authorized:false,scope:'Official read-only APIs and private owner ledgers.'};
  const kpi=(id,label,unit,value,status,extra={})=>({id,label,unit,value,status,change_24h:null,change_7d:null,...extra});
  const stages=[['content','Posts published (30d)'],['reach','Views (28d)'],['clicks','Offer-page clicks (30d)'],['bookings','Calls booked (30d)'],['deals','Open deals (now)'],['won','Deals won (30d)'],['cash','Cash received (30d, INR)']];
  if(st.empty)return {...base,live_enabled:false,last_refresh:{fetched_at:null,next_allowed_at:null},
   kpis:[kpi('cash_30d','Cash received (30d, INR)','INR',null,'not_connected'),kpi('open_deals','Open deals','deals',null,'not_connected'),kpi('audience','Total followers','people',null,'not_connected')],
   platforms:{YouTube:off('YouTube','Connect the YouTube Analytics API.'),Instagram:off('Instagram','Connect Instagram Insights.'),LinkedIn:off('LinkedIn','Connect LinkedIn.')},business:{},
   funnel:stages.map(([stage,label])=>({stage,label,value:null,source:null,conversion_pct:null})),monetization:monetization({},null),freshness:[]};
  const at=iso(analyticsState.refreshedAt||now-3*3600000),cash30=cash()||{};
  return {...base,live_enabled:true,last_refresh:{fetched_at:at,next_allowed_at:analyticsState.refreshedAt?iso(analyticsState.refreshedAt+1800000):null},
   kpis:[kpi('cash_30d','Cash received (30d, INR)','INR',cash30.INR??null,'ok',{by_currency:cash30,change_7d:45000}),kpi('open_deals','Open deals','deals',2,'ok',{by_currency:{INR:'150000',USD:'4000'},change_24h:1}),
    kpi('bookings_30d','Calls booked (30d)','calls',3,'ok'),kpi('wins_30d','Deals won (30d)','deals',1,'ok'),kpi('audience','Total followers','people',3082,'partial',{complete:false,change_7d:-4}),
    kpi('views_28d','Views (28d, YouTube + Instagram)','views',41200,'ok',{change_24h:350}),kpi('content_30d','Posts published (30d)','posts',14,'ok'),kpi('emails_sent_7d','Emails sent (7d)','emails',null,'not_connected')],
   platforms:{YouTube:{label:'YouTube',status:'ok',source:'youtube_analytics',fetched_at:at,metrics:{subscribers:312,views_28d:15800,watch_hours_28d:96,watch_hours_365d:1240,shorts_views_90d:180000,uploads_30d:4,avg_viewed_pct:62},publishing:{published_30d:4,scheduled:2}},
    Instagram:{label:'Instagram',status:'manual',source:'manual',fetched_at:ago(50),metrics:{followers:1830,reach_28d:25400,saves_28d:410,shares_28d:380}},
    LinkedIn:off('LinkedIn','Add the LinkedIn token to turn on live numbers.')},
   business:{pipeline:{status:'ok',source:'native_crm',metrics:{open_deals:2,wins_30d:1,wins_lifetime:1,emails_out_30d:6,replies_in_30d:2}},
    cash:{status:'ok',source:'verified_receipts',metrics:{receipts:Object.keys(receipts.items).length,receipts_30d:1,cash_total:cash()}},
    email:{status:'error',metrics:{},reason:'Gmail API 503',hint:'FRIDAY will retry on the next scheduled refresh.'},
    calendly:{label:'Calendly',status:'ok',metrics:{bookings_30d:3,held_30d:2,upcoming:1,from_offer_pages:1,from_social:2}}},
   funnel:[{stage:'content',label:'Posts published (30d)',value:14,source:'platforms+publora',conversion_pct:null},{stage:'reach',label:'Views (28d)',value:41200,source:'platforms',conversion_pct:294285.71},
    {stage:'clicks',label:'Offer-page clicks (30d)',value:null,source:'not_connected',conversion_pct:null},{stage:'bookings',label:'Calls booked (30d)',value:3,source:'calendly_api',conversion_pct:null},
    {stage:'deals',label:'Open deals (now)',value:2,source:'native_crm',conversion_pct:66.67},{stage:'won',label:'Deals won (30d)',value:1,source:'native_crm',conversion_pct:50},{stage:'cash',label:'Cash received (30d, INR)',value:cash30.INR??null,source:'verified_receipts',conversion_pct:null}],
   monetization:monetization(growth.snaps,cash()),
   freshness:[{source:'youtube',label:'YouTube',status:'ok',fetched_at:at,age_minutes:180,reason:null,hint:null},{source:'instagram',label:'Instagram',status:'manual',fetched_at:ago(50),reason:null,hint:null},
    {source:'linkedin',label:'LinkedIn',status:'not_connected',fetched_at:null,reason:'No token configured',hint:'Add the LinkedIn token to turn on live numbers.'},{source:'email',label:'Email',status:'error',fetched_at:ago(0.5),reason:'Gmail API 503',hint:null}]};
 }
 function snapshot(b,commit){
  const opt=['subscribers_or_followers','uploads_90d','watch_hours_365d','shorts_views_90d','stayed_to_watch_pct','avg_viewed_pct','saves','shares','reach','qualified_inquiries','monetized_streams'];
  const req=commit?['action','channel','observed_at','revision','digest','confirm']:['action','channel','observed_at'];
  if(!subset(b,req,opt)||!['YouTube','Instagram','LinkedIn'].includes(b.channel)||!isoTz(b.observed_at)||Date.parse(b.observed_at)>now+60000)return bad('snapshot fields');
  for(const k of opt.slice(0,10)){if(!(k in b))continue;const v=b[k];if(k.endsWith('_pct')?(typeof v!=='number'||v<0||v>100):(!Number.isInteger(v)||v<0))return bad('snapshot value '+k)}
  if('monetized_streams' in b&&(!Array.isArray(b.monetized_streams)||b.monetized_streams.some(s=>!['adsense','sponsorship','affiliate','digital_product','service_pilot'].includes(s))))return bad('snapshot streams');
  const snap={...b};for(const k of ['action','revision','digest','confirm'])delete snap[k];
  const digest=digestOf({snap,r:growth.snapRev});
  if(!commit)return ok({state:'PREVIEW',revision:growth.snapRev,digest,monetization:monetization({...growth.snaps,[b.channel]:snap},null),send_authorized:false});
  if(b.confirm!==true)return bad('snapshot confirm');const s=stale('r5_growth_snapshot_commit');if(s)return s;
  if(b.revision!==growth.snapRev||b.digest!==digest)return {status:409,body:{error:'Exact current preview required'}};
  growth.snaps[b.channel]=snap;growth.snapRev++;return ok({state:'RECORDED',channel:b.channel,monetization:monetization(growth.snaps,null),send_authorized:false});
 }
 function respond(r){return {ok:r.status>=200&&r.status<300,status:r.status,json:async()=>JSON.parse(JSON.stringify(r.body))}}
 async function fetchImpl(url,init={}){
  url=String(url);
  if(url==='config.json'||url.endsWith('/config.json'))return respond({status:200,body:{...CONFIG,redirect:opts.redirect}});
  if(url===CONFIG.domain+'/oauth2/token'){
   if(init.method!=='POST'||init.credentials!=='omit'||init.redirect!=='error'||init.cache!=='no-store')violations.push('token request options');
   return respond({status:200,body:{id_token:idToken({nonce:opts.nonce||'mocknonce',aud:CONFIG.client_id,email:'admin@launchlayer.in',email_verified:'true',exp:Math.floor(now/1000)+(opts.ttl||3600),token_use:'id'}),access_token:'x',token_type:'Bearer',expires_in:3600}});
  }
  const isChat=url===CONFIG.endpoint,isFury=url===FURY;
  if(!isChat&&!isFury)throw new Error('Unexpected URL '+url);
  if(init.method!=='POST'||init.credentials!=='omit'||init.redirect!=='error'||init.cache!=='no-store'||!/^Bearer \S+$/.test(init.headers?.Authorization||'')||init.headers?.['Content-Type']!=='application/json')violations.push('API request options for '+url);
  let body;try{body=JSON.parse(init.body)}catch{violations.push('non-JSON body');return respond({status:400,body:{error:'bad json'}})}
  calls.push({endpoint:isFury?'nick-fury':'chat',action:body.action,body});
  if(st.fail.has(body.action))return respond({status:502,body:{error:'FRIDAY is unavailable; no automatic retry'}});
  const table=isFury?furyHandlers:handlers,fn=table[body.action];
  if(!fn){violations.push('Unknown action '+body.action);return respond({status:400,body:{error:'Unknown action'}})}
  if(opts.delay)await new Promise(r=>setTimeout(r,opts.delay));
  return respond(fn(body));
 }
 return {fetch:fetchImpl,calls,violations,state:st,ids,config:CONFIG,fury:FURY,today};
}
const api={createMock,digestOf,hex,CONFIG};
if(typeof module!=='undefined'&&module.exports)module.exports=api;else root.FridayMock=api;
})(typeof globalThis!=='undefined'?globalThis:this);
