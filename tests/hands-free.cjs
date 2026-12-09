const vm=require('node:vm'),assert=require('node:assert/strict');
const script=require('node:fs').readFileSync('docs/index.html','utf8').split('<script>')[1].split('</script>')[0].replace('draw(0);','');
const ui={},calls=[],speech=[],events={},timers=new Map();
let mic=null,local='available',seq=0;
class Recognition{
 processLocally=false;
 static async available(){return local}
 start(){assert.equal(mic,null);mic=this}
 abort(){if(mic===this)mic=null}
}
const device={localService:true,lang:'en-US',voiceURI:'test',name:'Local'};
const ctx={
 document:{getElementById:id=>ui[id]??={dataset:{},hidden:true,children:[],setAttribute(){},append(){},replaceChildren(){},click(){return this.onclick()}},
 createElement:()=>({}),querySelectorAll:()=>[],addEventListener:(name,fn)=>events[name]=fn},
 window:{addEventListener(){},SpeechRecognition:Recognition,speechSynthesis:{getVoices:()=>[device],cancel(){},speak:s=>speech.push(s)}},
 SpeechSynthesisUtterance:class{constructor(text){this.text=text}},
 setInterval(){},setTimeout(fn,delay){timers.set(++seq,{fn,delay});return seq},clearTimeout:id=>timers.delete(id),
 async fetch(url,opts){
  const body=JSON.parse(opts.body);calls.push(body);
  return {ok:true,json:()=>({answer:'Briefing ready.',remaining:{daily:18,monthly:298}})}
 }
};
vm.runInNewContext(script+"\naccess='demo';function render(){};el('scope').value='LinkedIn'",ctx);
function tick(delay){
 const entry=[...timers].find(([,v])=>v.delay===delay);assert.ok(entry,'missing timer '+delay);
 timers.delete(entry[0]);entry[1].fn()
}
async function hear(text){
 const r=mic;r.onresult({results:[[{transcript:text}]]});
 if(r===mic){mic=null;r.onend()}
 await new Promise(resolve=>setImmediate(resolve))
}
(async()=>{
 await ui.hands.click();assert.ok(mic.processLocally);
 await hear('unrelated conversation');assert.equal(calls.length,0);tick(350);
 await hear('Hey, Friday!');assert.equal(calls.length,0);assert.equal(mic,null);
 speech.pop().onend();tick(350);
 await hear('How are sales?');assert.equal(calls.length,1);assert.equal(mic,null);
 speech.pop().onend();tick(350);
 await hear('What should we do next?');assert.match(calls[1].previous,/How are sales/);
 speech.pop().onend();tick(350);tick(30000);
 await hear('do not send this');assert.equal(calls.length,2);tick(350);
 await hear('Hey Friday, brief me');assert.equal(calls[2].message,'brief me');
 speech.pop().onend();tick(350);await hear('go to sleep');tick(350);
 await hear('stop listening');assert.equal(mic,null);assert.equal(timers.size,0);
 local='unavailable';await ui.hands.click();assert.equal(mic,null);
 ui.online.checked=true;await ui.hands.click();assert.equal(mic.processLocally,false);
 ctx.document.hidden=true;events.visibilitychange();assert.equal(mic,null);
 assert.equal(calls.length,3);console.log('Wake, follow-up, speech pause, timeout, stop, opt-in and tab visibility passed');
})();
