const vm=require('node:vm'),assert=require('node:assert/strict');
const src=require('node:fs').readFileSync('docs/index.html','utf8').split('<script>')[1].split('</script>')[0]
  .replace('draw(0);','');
const ui={},calls=[],spoken=[];
let mic;
class SpeechRecognition{start(){mic=this}stop(){this.onend()}}
const device={localService:true,lang:'en-IE',voiceURI:'demo',name:'Test'};
const ctx={
 document:{getElementById:id=>ui[id]??={dataset:{},children:[],hidden:true,replaceChildren(){},append(){},click(){this.onclick()}},createElement:()=>({}),querySelectorAll:()=>[]},
 window:{addEventListener(){},SpeechRecognition,speechSynthesis:{cancel(){},getVoices:()=>[device],speak:s=>spoken.push(s.text)}},
 SpeechSynthesisUtterance:class{constructor(text){this.text=text}},
 setInterval(){},async fetch(url,opts){
  const body=JSON.parse(opts.body);calls.push(body);
  return {ok:true,json:()=>({answer:'Please confirm.',remaining:{daily:18,monthly:290},
    proposal:{agent:'Vision',channel:'LinkedIn',message:'focus cloud cost'}})}
 }
};
vm.runInNewContext(src+"\naccess='fake';function render(){};el('scope').value='LinkedIn'",ctx);
async function talk(transcript){
 ui.mic.click();mic.onresult({results:[[{transcript}]]});mic.onend();
 await new Promise(resolve=>setImmediate(resolve))
}
(async()=>{
 await talk('Friday, focus on AWS bills');
 assert.deepEqual(calls.map(c=>c.action),['ask']);
 assert.ok(spoken[0].includes('confirm focus'));
 await talk('Discard.');
 assert.equal(calls.length,1);
 await talk('focus cloud cost');
 assert.equal(calls[1].action,'ask');
 await talk('Confirm focus.');
 assert.equal(calls[2].action,'queue');
 assert.equal(calls[2].message,'focus cloud cost');
 assert.equal(calls[3].action,'status');
 console.log('Simulated voice, speech output, discard and confirm passed');
})();
