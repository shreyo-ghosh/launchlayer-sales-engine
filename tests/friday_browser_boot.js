// Browser-only test shim injected by tests/friday_serve.py. Seeds the PKCE
// session for ?code=mockcode&state=mockstate and routes fetch to FridayMock.
(function(){
 'use strict';
 const q=new URLSearchParams(location.search);
 if(q.get('code')==='mockcode')sessionStorage.setItem('friday.next.pkce',JSON.stringify({verifier:'mockverifier',state:'mockstate',nonce:'mocknonce',at:Date.now()}));
 const mock=window.FridayMock.createMock({redirect:location.origin+location.pathname,empty:q.get('mock')==='empty',fresh:q.get('mock')==='fresh',pepperBudget:q.get('pepper')==='ready',pepperSynced:q.get('pepper')==='ready',delay:Number(q.get('delay')||0)});
 for(const a of (q.get('fail')||'').split(',').filter(Boolean))mock.state.fail.add(a);
 window.__fridayMock=mock;
 const real=window.fetch.bind(window);
 window.fetch=(url,init)=>{
  const u=String(url);
  if(u==='config.json'||u.startsWith(mock.config.domain)||u.startsWith(mock.config.endpoint.replace(/\/chat$/,'')))return mock.fetch(u,init);
  return real(url,init);
 };
})();
