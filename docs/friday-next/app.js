"use strict";
const el = id => document.getElementById(id);
const base = location.origin + location.pathname;
const storage = "friday.next.pkce";
let config, token = "", expires = 0, revision = 0, busy = false;
let authStage = "initialization";
const status = s => { el("status").textContent=s; };
const b64 = bytes => btoa(String.fromCharCode(...bytes)).replace(/\+/g,"-").replace(/\//g,"_").replace(/=+$/,"");
const random = () => b64(crypto.getRandomValues(new Uint8Array(32)));
function render(data) {
  revision=data.revision; el("messages").replaceChildren();
  for(const m of data.messages) {
    const p=document.createElement("article"), title=document.createElement("strong"), body=document.createElement("p");
    title.textContent=m.role==="user"?"You":"FRIDAY"; body.textContent=m.content;
    p.append(title,body);el("messages").append(p);
  }
  el("messages").scrollTop=el("messages").scrollHeight;
}
function lock(message) {
  token="";expires=0;revision=0;el("messages").replaceChildren();
  el("message").value="";el("workspace").hidden=true;el("logout").hidden=true;el("clear").hidden=true;
  el("login").hidden=false;status(message);
}
function claims(id) {
  const s=id.split(".")[1].replace(/-/g,"+").replace(/_/g,"/");
  return JSON.parse(new TextDecoder().decode(Uint8Array.from(atob(s),c=>c.charCodeAt(0))));
}
async function api(data) {
  if(!token||Date.now()>=expires){lock("Session expired. Sign in again.");throw new Error("Session expired");}
  const requestToken=token;
  const response=await fetch(config.endpoint,{method:"POST",headers:{Authorization:"Bearer "+token,"Content-Type":"application/json"},body:JSON.stringify(data),cache:"no-store",credentials:"omit",redirect:"error"});
  if(response.status===401||response.status===403){lock("Sign in with the authorized business account.");throw new Error("API authorization HTTP "+response.status);}
  const result=await response.json();
  if(token!==requestToken||Date.now()>=expires)throw new Error("Session ended");
  if(!response.ok) throw new Error(result.error||"Request failed");
  return result;
}
el("login").onclick=async()=>{
  const verifier=random(),state=random(),nonce=random();
  const challenge=b64(new Uint8Array(await crypto.subtle.digest("SHA-256",new TextEncoder().encode(verifier))));
  sessionStorage.setItem(storage,JSON.stringify({verifier,state,nonce,at:Date.now()}));
  location.assign(config.domain+"/oauth2/authorize?"+new URLSearchParams({response_type:"code",client_id:config.client_id,redirect_uri:config.redirect,scope:"openid email profile",identity_provider:"Google",code_challenge_method:"S256",code_challenge:challenge,state,nonce}));
};
el("logout").onclick=()=>{
  lock("Signed out");sessionStorage.removeItem(storage);
  location.assign(config.domain+"/logout?"+new URLSearchParams({client_id:config.client_id,logout_uri:config.redirect}));
};
async function task(data){
  if(busy)return;busy=true;el("send").disabled=true;el("clear").disabled=true;status("Working…");
  try{render(await api(data));status("Connected · conversation saved");if(data.action==="ask")el("message").value="";}
  catch(e){status(e.message);}
  finally{busy=false;el("send").disabled=false;el("clear").disabled=false;}
}
el("send").onclick=()=>task({action:"ask",message:el("message").value,revision});
el("clear").onclick=()=>{if(confirm("Clear the saved conversation?"))task({action:"clear",confirm:true});};
async function start(){
  const params=new URLSearchParams(location.search),code=params.get("code"),state=params.get("state");
  const oauthError=params.get("error");
  if(params.has("code")||params.has("error"))history.replaceState(null,"",base);
  try{
    const r=await fetch("config.json",{cache:"no-store",redirect:"error"});
    if(!r.ok)throw new Error();
    config=await r.json();
    if(!/^https:\/\/[a-z0-9-]+\.auth\.ap-south-1\.amazoncognito\.com$/.test(config.domain)||!/^https:\/\/[a-z0-9]+\.execute-api\.ap-south-1\.amazonaws\.com\/chat$/.test(config.endpoint)||config.redirect!==base||!/^[a-z0-9]+$/.test(config.client_id))throw new Error();
  }catch{status("SSO stack not configured yet.");return;}
  el("login").disabled=false;
  if(!code){sessionStorage.removeItem(storage);lock(oauthError?"Google/Cognito authorization rejected ("+(/^[a-z_]+$/.test(oauthError)?oauthError:"unknown_error")+"). Sign in again.":"Sign in with your business Google account.");return;}
  try{
    authStage="PKCE browser session";
    const saved=JSON.parse(sessionStorage.getItem(storage)||"null");sessionStorage.removeItem(storage);
    if(!saved||saved.state!==state||Date.now()-saved.at>600000)throw new Error();
    authStage="Cognito token exchange";
    const r=await fetch(config.domain+"/oauth2/token",{method:"POST",headers:{"Content-Type":"application/x-www-form-urlencoded"},body:new URLSearchParams({grant_type:"authorization_code",client_id:config.client_id,code,redirect_uri:config.redirect,code_verifier:saved.verifier}),credentials:"omit",cache:"no-store",redirect:"error"});
    if(!r.ok){authStage+=" HTTP "+r.status;throw new Error();}
    authStage="ID token validation";
    const data=await r.json(),c=claims(data.id_token);
    for(const [label,valid] of [["nonce",c.nonce===saved.nonce],["audience",c.aud===config.client_id],["email",c.email==="admin@launchlayer.in"],["verified email",String(c.email_verified).toLowerCase()==="true"],["expiry",c.exp*1000>Date.now()]]){if(!valid){authStage+=" ("+label+")";throw new Error();}}
    token=data.id_token;expires=c.exp*1000;
    authStage="Authenticated memory API";
    try{render(await api({action:"history"}));}catch(e){if(/^API authorization HTTP (401|403)$/.test(e.message))authStage+=" ("+e.message+")";else authStage+=" (request failed)";throw e;}
    el("login").hidden=true;el("logout").hidden=false;el("workspace").hidden=false;el("clear").hidden=false;status("Connected · private conversation");
    setTimeout(()=>lock("Session expired. Sign in again."),Math.max(0,expires-Date.now()));
  }catch{lock("Sign-in failed at: "+authStage+". No credentials exposed. Sign in again with admin@launchlayer.in.");}
}
start();
