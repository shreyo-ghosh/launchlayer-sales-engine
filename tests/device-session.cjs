// Exercise the dashboard's real sign-in handlers with a synthetic file and API.
const vm = require('node:vm'), assert = require('node:assert/strict');
const script = require('node:fs').readFileSync('docs/index.html','utf8').split('<script>')[1]
  .split('</script>')[0].replace('draw(0);','').replace('restore();setInterval','ready=restore();setInterval');
const master='a'.repeat(43), token='fd1_'+'b'.repeat(43);
let stored, revoked=false;
async function openTab(){
  const elements={remember:{checked:false}};
  const context={
    document:{getElementById:id=>elements[id]??={children:[],hidden:true},querySelectorAll:()=>[]},
    window:{addEventListener(){}},location:{reload(){}},setInterval(){},
    localStorage:{getItem:()=>stored,setItem:(k,v)=>{stored=v},removeItem:()=>{stored=null}},
    async fetch(url,opts){
      const action=JSON.parse(opts.body).action;
      const auth=opts.headers.Authorization;
      if(action==='remember'){
        assert.equal(auth,'Bearer '+master);
        return {ok:true,json:()=>({token,expires:Date.now()/1000+1000})};
      }
      if(action==='forget')revoked=true;
      assert.ok(auth==='Bearer '+master||auth==='Bearer '+token);
      return {ok:true,json:()=>({})};
    }
  };
  vm.runInNewContext(script+'\nfunction render(){}',context);
  await context.ready;
  return elements;
}
(async()=>{
  const file={target:{files:[{name:'friday-access.key',size:43,text:async()=>master}]}};
  const first=await openTab();
  await first.access.onchange(file);
  assert.equal(stored,undefined);
  const next=await openTab();
  assert.equal(next.workspace?.hidden??true,true);
  next.remember.checked=true;
  await next.access.onchange(file);
  assert.equal(stored.includes(master),false);
  const restored=await openTab();
  assert.equal(restored.workspace.hidden,false);
  await restored.forget.onclick();
  assert.ok(revoked);
  assert.equal(stored,null);
  console.log('Tab-only, remember, restore and forget passed');
})();
