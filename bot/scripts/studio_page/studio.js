"use strict";
const $=i=>document.getElementById(i),make=(t,p={},...k)=>{const e=Object.assign(document.createElement(t),p);e.append(...k);return e};
const hex=c=>"#"+c.map(v=>Math.round(v*255).toString(16).padStart(2,"0")).join(""),rgb=h=>[1,3,5].map(i=>parseInt(h.slice(i,i+2),16)/255);
let C,by={},heldBy={},look,stage={pose:"Standing",at:0,yaw:20,pitch:4,view:"body",light:"studio",backdrop:"Clear"},card="",key="",home={mode:"local"};
const cap=s=>s.charAt(0).toUpperCase()+s.slice(1),wait=ms=>new Promise(r=>setTimeout(r,ms));
const PLACE={tshirt:"T-shirt",shortsleeveshirt:"Short-sleeved shirt",tanktop:"Tank top",fullhat:"Full hat",jackethat:"Jacket, hood up",jackethatbulky:"Bulky jacket, hood up",jacketbulky:"Bulky jacket",jacketdown:"Jacket, hood down",sweaterhat:"Hoodie, hood up",pantsextra:"Dungarees",torsoextravest:"Vest",torsoextravestbullet:"Bulletproof vest",torsoextra:"Apron or extra",maskeyes:"Mask over eyes",maskfull:"Full mask",fullsuit:"Full suit",fullsuithead:"Full suit with head",shortsshort:"Short shorts",shortpants:"Shorts",neck:"Neck",beltextra:"Holster",zeddmg:"Zombie damage"};
const place=l=>PLACE[l]||C.places[l]||cap(l);
function say(t,bad){$("say").textContent=t;$("say").classList.toggle("bad",!!bad)}

// ---- the server ----------------------------------------------------------------------------------------------------
async function call(path,body,tries=4){
 const headers={};if(key)headers.Authorization="Bearer "+key;if(body)headers["Content-Type"]="application/json";
 let r;
 try{r=await fetch("api/"+path,body?{method:"POST",headers,body:JSON.stringify(body)}:{headers})}
 catch{if(tries>1){await wait(700);return call(path,body,tries-1)}throw Error("No connection to the studio.")}
 if(r.status===503&&tries>1){say("Others are being drawn first...");await wait(900);return call(path,body,tries-1)}
 if(r.status===401&&key&&path!=="enter"){key="";say("The studio was open for a long time. Close it and open it again with /studio.",true)}
 if(!r.ok)throw Error((await r.json().catch(()=>({}))).error||"The studio did not answer.");
 return r;
}

// ---- inside Discord: the messages its Embedded App SDK sends (handshake, READY, AUTHORIZE) --------------------------
function discord(){
 const q=new URLSearchParams(location.search),frame=q.get("frame_id");
 if(!frame)return null;
 const to=window.parent.opener??window.parent,origin=document.referrer?new URL(document.referrer).origin:"*";
 const theirs=new Set(["https://discord.com","https://discordapp.com","https://ptb.discord.com","https://canary.discord.com"]);
 const open={};let ready;const isReady=new Promise(r=>ready=r);
 addEventListener("message",e=>{
  if(!theirs.has(e.origin)||!Array.isArray(e.data)||e.data[0]!==1)return;
  const m=e.data[1]||{};
  if(m.cmd==="DISPATCH"){if(m.evt==="READY")ready();return}
  const o=open[m.nonce];if(!o)return;delete open[m.nonce];
  m.evt==="ERROR"?o[1](Error(m.data?.message||"Discord refused.")):o[0](m.data);
 });
 return{instance:q.get("instance_id")||"",async code(client_id){
  to.postMessage([0,{v:1,encoding:"json",client_id,frame_id:frame}],origin);
  await Promise.race([isReady,wait(15000).then(()=>{throw Error("Discord did not answer. Close the studio and open it again.")})]);
  const nonce=crypto.randomUUID();
  return(await new Promise((ok,no)=>{open[nonce]=[ok,no];to.postMessage([1,{cmd:"AUTHORIZE",nonce,args:{client_id,response_type:"code",state:"",prompt:"none",scope:["identify"]}}],origin)})).code;
 }};
}
async function enter(){
 home=await(await call("start")).json();
 if(home.mode==="local")return;
 const d=discord(),ticket=new URLSearchParams(location.hash.slice(1)).get("t");
 history.replaceState(null,"",location.pathname+location.search);
 let ask;
 if(ticket)ask={ticket};
 else if(d){say("Asking Discord who you are...");ask={code:await d.code(home.client_id),instance:d.instance}}
 else throw Error("Open the studio in Discord with /studio.");
 Object.assign(home,await(await call("enter",ask)).json());key=home.token;
 $("who").textContent=home.name;$("cardlook").hidden=!home.linked;$("nolink").hidden=!!home.linked;$("reset").hidden=!home.custom;
 $("outhead").textContent="Show it to the others";$("out").textContent="Post in the channel";$("outnote").textContent="The bot posts the picture with your name in the channel where you opened the studio.";
}

// ---- pictures: one at a time, the newest wish wins; a rough one while hands move, a sharp one when they rest --------
const kept=new Map();
let told="",busy=false,again=null,later=0,moving=false;
function keep(k,url){kept.set(k,url);if(kept.size>70){const[a,u]=kept.entries().next().value;if($("pic").src!==u)URL.revokeObjectURL(u);kept.delete(a)}}
const snap=(v,s)=>Math.round(v/s)*s;
function wish(size){
 const s={...stage};
 if(size==="quick"){s.yaw=snap(s.yaw,10);s.pitch=snap(s.pitch,6)}
 return card?["card",{look,...s,card}]:["render",{look,...s,size}];
}
async function show(size){
 clearTimeout(later);
 size=size||(moving&&!card?"quick":"preview");
 const[path,ask]=wish(size),k=path+JSON.stringify(ask),old=kept.get(k);
 if(old){kept.delete(k);kept.set(k,old);$("pic").src=old;after(size);return}
 if(busy){again=size;return}
 busy=true;const spin=setTimeout(()=>$("stage").classList.add("busy"),350);
 let good=false;
 try{
  const url=URL.createObjectURL(await(await call(path,ask)).blob());
  keep(k,url);good=true;
  if(!again||moving)$("pic").src=url;
  if(!again&&size!=="sharp")say(told||(card?"A sample card with this survivor.":home.mode==="local"||!moving?look.worn.length+" clothes on. Drag to turn.":""));told="";
 }catch(e){say(e.message,true)}
 clearTimeout(spin);$("stage").classList.remove("busy");busy=false;
 if(again){const s=again;again=null;show(moving?"quick":s==="quick"?"preview":s)}else if(good)after(size);
}
function after(size){if(card||moving)return;if(size==="quick")later=setTimeout(()=>show("preview"),60);else if(size==="preview")later=setTimeout(()=>show("sharp"),700)}

// ---- the controls -----------------------------------------------------------------------------------------------------
function options(e,list,value,none){e.replaceChildren(...(none?[new Option(none,"")]:[]),...list.map(v=>Array.isArray(v)?new Option(v[1],v[0]):new Option(v,v)));e.value=value??""}
const press=(id,v)=>{for(const b of $(id).children)b.setAttribute("aria-pressed",b.dataset.v===v)};
const sex=()=>look.female?"female":"male",most=o=>Math.max(0,...Object.values(o||{})),spaced=s=>s.replace(/([a-z])([A-Z])/g,"$1 $2");
function tab(v){document.body.dataset.tab=v;for(const b of $("tabs").children)b.setAttribute("aria-selected",b.dataset.v===v);for(const s of document.querySelectorAll(".side"))s.scrollTop=0}
function fill(){
 press("sex",look.female?"1":"");press("view",stage.view);press("cards",card);$("stage").classList.toggle("card",!!card);
 options($("skin"),C.skins.filter(s=>s.toLowerCase().startsWith(sex())).map((s,i)=>[s,"Tone "+(i+1)]),look.skin);
 options($("hair"),C.hair[sex()].map(s=>[s,spaced(s)]),look.hair?.style,"None");
 options($("beard"),C.beards.map(s=>[s,spaced(s)]),look.beard?.style,"None");
 $("beardrow").hidden=look.female;
 $("hairc").value=hex(look.hair?.color||[.2,.13,.09]);$("beardc").value=hex(look.beard?.color||look.hair?.color||[.2,.13,.09]);
 $("blood").value=most(look.blood);$("dirt").value=most(look.dirt);
 for(const k of["pose","at","yaw","pitch","light","backdrop"])$(k).value=stage[k];
 worn();held();search();
}
const MANY=120;let shown=MANY;
function search(more){
 shown=more===true?shown+MANY:MANY;
 const q=$("find").value.trim().toLowerCase().split(/\s+/),l=$("loc").value,s=look.female?"f":"m",has=new Set(look.worn.map(w=>w.type));
 const hits=C.clothes.filter(c=>(!l||c.loc===l)&&c.sexes.includes(s)&&q.every(w=>c.words.includes(w)));
 $("found").replaceChildren(...hits.slice(0,shown).map(c=>{const b=make("button",{title:c.type,onclick:()=>{has.has(c.type)?take(c.type):wear(c)}},make("span",{textContent:c.name}),make("small",{textContent:has.has(c.type)?"on, tap to take off":place(c.loc)}));b.setAttribute("aria-pressed",has.has(c.type));return make("li",{},b)}));
 if(!hits.length)$("found").append(make("li",{className:"note",textContent:"Nothing by that name here."}));
 if(hits.length>shown)$("found").append(make("li",{},make("button",{textContent:`Show more (${hits.length-shown} left)`,onclick:()=>search(true)})));
 if(!more)$("found").scrollTop=0;
}
function mark(){const y=$("found").scrollTop,n=shown;search();if(n>MANY){shown=n-MANY;search(true)}$("found").scrollTop=y}
function take(type){look.worn=look.worn.filter(w=>w.type!==type);worn();mark();show()}
function wear(c,quiet){
 look.worn=look.worn.filter(w=>{const o=by[w.type];return !(o.loc===c.loc||C.apart.has(o.loc+"|"+c.loc))});look.worn.push({type:c.type});
 const at=t=>{const i=C.order.indexOf(by[t].loc);return i<0?C.order.indexOf("back")-.5:i};
 look.worn.sort((a,b)=>at(a.type)-at(b.type));
 if(quiet)return;
 worn();mark();show();
}
function worn(){
 $("worn").replaceChildren(...look.worn.map(w=>{
  const c=by[w.type],more=make("div",{className:"more"});
  for(const k of["tex","base"])if(c[k]>1&&(k==="tex"||c.tex<2)){const s=make("select",{ariaLabel:"Pattern of "+c.name,onchange:()=>{w[k]=+s.value;show()}});
   s.append(...Array.from({length:c[k]},(_,i)=>new Option("Pattern "+(i+1),i)));s.value=w[k]||0;more.append(s)}
  const t=make("input",{type:"color",title:"Dye",ariaLabel:"Dye "+c.name,value:hex(w.tint||[1,1,1]),oninput:()=>{w.tint=rgb(t.value);show()}});more.append(t);
  if(/shirt|tank|sweater|jacket/i.test(c.loc)&&C.decals.length){const d=make("select",{ariaLabel:"Print on "+c.name,onchange:()=>{w.decal=d.value||undefined;show()}});options(d,C.decals.map(v=>[v,v.replace(/DECAL$/,"").replace(/_/g," ")]),w.decal,"No print");more.append(d)}
  return make("li",{className:"on"},make("div",{className:"top"},make("b",{textContent:c.name}),make("small",{textContent:place(c.loc)}),
   make("button",{textContent:"Remove",ariaLabel:"Remove "+c.name,onclick:()=>take(w.type)})),more)}));
 if(!look.worn.length)$("worn").append(make("li",{className:"note",textContent:"Nothing yet. Pick something under Clothes."}));
}
const where=s=>s==="primary"?"Right hand":s==="secondary"?"Left hand":cap(s.replace(/_/g," "));
function things(){
 const q=$("thing").value.trim().toLowerCase().split(/\s+/),any=!!q[0],hits=any?C.held.filter(c=>q.every(w=>c.words.includes(w))):[];
 $("things").hidden=!any;
 $("things").replaceChildren(...hits.slice(0,40).map(c=>make("li",{},make("button",{title:c.type,onclick:()=>{
  look.held=look.held.filter(v=>v.at!==$("spot").value);look.held.push({at:$("spot").value,type:c.type});$("thing").value="";things();held();show()}},make("span",{textContent:c.name}),make("small",{textContent:where($("spot").value)})))));
 if(any&&!hits.length)$("things").append(make("li",{className:"note",textContent:"Nothing by that name here."}));
}
function held(){
 $("held").replaceChildren(...look.held.map(h=>make("li",{className:"on"},make("div",{className:"top"},make("b",{textContent:heldBy[h.type]?.name||h.type}),
  make("small",{textContent:where(h.at)}),make("button",{textContent:"Remove",ariaLabel:"Remove "+(heldBy[h.type]?.name||h.type),onclick:()=>{look.held=look.held.filter(v=>v!==h);held();show()}})))));
}
const EVEN=["Chest","Stomach","Head","Neck","HandL","HandR","LArmL","LArmR","UArmL","UArmR","ULegL","ULegR","LLegL","LLegR","Back"];
function stain(k,v){const o=v>0?Object.fromEntries(EVEN.map((p,i)=>[p,+(v*(i%3===1?.55:1)).toFixed(2)])):{};look[k]={...o};for(const w of look.worn)w[k]={...o}}
function random(){
 const any=l=>l[Math.floor(Math.random()*l.length)],s=look.female?"f":"m",of=(...l)=>C.clothes.filter(c=>l.includes(c.loc)&&c.sexes.includes(s)&&c.type.startsWith("Base."));
 look.worn=[];look.held=[];
 look.skin=any(C.skins.filter(v=>v.toLowerCase().startsWith(sex())));look.hair={style:any(C.hair[sex()]),color:any([[.1,.07,.05],[.3,.18,.1],[.55,.4,.2],[.35,.12,.06]])};
 look.beard=look.female||Math.random()<.5?undefined:{style:any(C.beards),color:look.hair.color};
 for(const[p,l]of[[1,["shoes"]],[1,["pants"]],[1,["tshirt","shirt","shortsleeveshirt"]],[.6,["jacket","sweater"]],[.4,["hat"]],[.4,["back"]]]){const c=Math.random()<p&&any(of(...l));if(c)wear(c,true)}
}
const change=(k,f)=>$(k).addEventListener("input",()=>{f($(k).value);show()});
// a slider moves like a hand: rough pictures until it is let go
function slide(k,f){const e=$(k);e.addEventListener("input",()=>{moving=true;f(+e.value);show()});e.addEventListener("change",()=>{moving=false;show()})}
async function doing(id,text,f){const b=$(id);b.disabled=true;if(text)say(text);try{await f()}catch(e){say(e.message,true)}b.disabled=false}
function names(list,now){options($("designs"),list,now||"",list.length?"Open a design":"No designs yet");$("drop").disabled=!now}
function take_on(d){look={worn:[],held:[],blood:{},dirt:{},...d.look};if(d.stage)stage={...stage,...d.stage};card="";fill();show()}

async function start(){
 try{await enter();say("Reading the closet...");C=await(await call("catalog")).json()}catch(e){return say(e.message,true)}
 C.apart=new Set(C.apart);for(const c of C.clothes)by[c.type]=c;for(const c of C.held)heldBy[c.type]=c;
 const twin={};for(const c of C.clothes){const k=c.name+"|"+c.loc;(twin[k]=twin[k]||[]).push(c)}
 for(const l of Object.values(twin))if(l.length>1)for(const c of l)c.name+=" ("+c.type.split(".").pop().replace(/_/g," ")+")";
 for(const c of[...C.clothes,...C.held])c.words=(c.name+" "+c.type).toLowerCase();
 look={female:false,skin:C.skins.find(s=>s.startsWith("Male")),hair:{style:"Messy",color:[.16,.1,.07]},worn:[],held:[],blood:{},dirt:{}};
 if(home.look)[look,stage]=[{...look,...home.look},{...stage,...home.stage}];
 else for(const t of["Base.Tshirt_DefaultTEXTURE_TINT","Base.Trousers_Denim","Base.Shoes_ArmyBoots"])if(by[t])wear(by[t],true);
 options($("loc"),[...new Set(C.clothes.map(c=>c.loc))].map(l=>[l,place(l)]).sort((a,b)=>a[1].localeCompare(b[1])),"","Every place");
 options($("pose"),C.poses);options($("light"),C.lights.map(l=>[l,cap(l)]));options($("backdrop"),C.backdrops);options($("spot"),C.spots.map(s=>[s,where(s)]),"primary");
 names(home.designs||C.designs||[]);
 $("cards").append(...[["","No card"],["memorial","Memorial"],["milestone","Milestone"],["id","ID"],["resident","Record"]].map(([v,t])=>{const b=make("button",{textContent:t,onclick:()=>{card=v;press("cards",v);$("stage").classList.toggle("card",!!v);show()}});b.dataset.v=v;return b}));
 for(const b of $("tabs").children)b.onclick=()=>tab(b.dataset.v);tab("clothes");
 $("find").oninput=$("loc").onchange=search;$("thing").oninput=$("spot").onchange=things;
 for(const b of $("sex").children)b.onclick=()=>{look.female=!!b.dataset.v;look.skin=C.skins.find(s=>s.toLowerCase().startsWith(sex()));if(!C.hair[sex()].includes(look.hair?.style))look.hair={style:look.female?"PonyTail":"Messy",color:look.hair?.color||[.2,.13,.09]};
  if(look.female)look.beard=undefined;look.worn=look.worn.filter(w=>by[w.type].sexes.includes(look.female?"f":"m"));fill();show()};
 for(const b of $("view").children)b.onclick=()=>{stage.view=b.dataset.v;press("view",stage.view);show()};
 change("skin",v=>look.skin=v);
 for(const k of["hair","beard"]){change(k,v=>look[k]=v?{style:v,color:rgb($(k+"c").value)}:undefined);change(k+"c",v=>{if(look[k])look[k].color=rgb(v)})}
 slide("blood",v=>stain("blood",v));slide("dirt",v=>stain("dirt",v));
 for(const k of["pose","light","backdrop"])change(k,v=>stage[k]=v);
 for(const k of["at","yaw","pitch"])slide(k,v=>stage[k]=v);
 $("bare").onclick=()=>{look.worn=[];look.held=[];fill();show()};
 $("random").onclick=()=>{random();fill();show()};
 $("save").onclick=()=>doing("save","",async()=>{const r=await(await call("save",{look,...stage,name:$("name").value})).json();names(r.designs,r.saved);say("Saved as "+r.saved+".")});
 $("designs").onchange=()=>{const n=$("designs").value;$("drop").disabled=!n;if(n)doing("designs","",async()=>{take_on(await(await call("open",{name:n})).json());$("name").value=n})};
 $("drop").onclick=()=>{const n=$("designs").value;if(n&&confirm_twice($("drop")))doing("drop","",async()=>{names((await(await call("delete",{name:n})).json()).designs);say("Deleted "+n+".")})};
 $("wear").onclick=()=>doing("wear","",async()=>{const r=await(await call("wear",{look,...stage})).json();$("reset").hidden=false;say(r.said)});
 $("reset").onclick=()=>doing("reset","",async()=>{const r=await(await call("reset",{})).json();$("reset").hidden=true;told=r.said;take_on(r)});
 $("out").onclick=()=>doing("out","Drawing the large picture...",async()=>{const r=await(await call(home.mode==="local"?"export":"share",{look,...stage,card,name:$("name").value||"survivor"})).json();say(r.said||"Picture kept: "+r.file)});
 const turn=(dx,dy)=>{stage.yaw=Math.round((stage.yaw+dx+540)%360)-180;stage.pitch=Math.round(Math.max(-20,Math.min(70,stage.pitch+dy)));$("yaw").value=stage.yaw;$("pitch").value=stage.pitch;show()};
 let from=null;const st=$("stage"),end=()=>{if(!from)return;from=null;moving=false;st.classList.remove("drag");show()};
 st.onpointerdown=e=>{if(card||e.button||from)return;from=[e.pointerId,e.clientX,e.clientY];st.setPointerCapture(e.pointerId);st.classList.add("drag")};
 st.onpointermove=e=>{if(!from||from[0]!==e.pointerId)return;const dx=e.clientX-from[1],dy=e.clientY-from[2];if(Math.abs(dx)+Math.abs(dy)<4)return;moving=true;turn(dx*.7,dy*.25);from=[e.pointerId,e.clientX,e.clientY]};
 st.onpointerup=st.onpointercancel=end;
 let rest=0;
 st.onkeydown=e=>{const d={ArrowLeft:[-10,0],ArrowRight:[10,0],ArrowUp:[0,6],ArrowDown:[0,-6]}[e.key];if(d&&!card){e.preventDefault();moving=true;turn(...d);clearTimeout(rest);rest=setTimeout(()=>{moving=false;show()},400)}};
 fill();show();
}
// no pop-ups inside Discord: the button itself asks
function confirm_twice(b){if(b.dataset.sure){delete b.dataset.sure;b.textContent="Delete";return true}b.dataset.sure=1;b.textContent="Sure?";setTimeout(()=>{delete b.dataset.sure;b.textContent="Delete"},3000);return false}
// a second one-time link opened in this same tab changes only what is after the #
addEventListener("hashchange",()=>{if(location.hash.startsWith("#t="))location.reload()});
start();
