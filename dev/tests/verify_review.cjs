/* Node DOM smoke test. Pass the trusted output directory of a local run. */
const fs=require('fs'),assert=require('assert/strict'),vm=require('vm'),path=require('path');
const dir=process.argv[2],h=fs.readFileSync(path.join(dir,'review.html'),'utf8');
const data=h.match(/<script id="data" type="application\/json">([\s\S]*?)<\/script>/)[1];
const {rows,chapters,checks,issues,source,summary,tracks,media}=JSON.parse(data);
const elements={};
function el(){return {children:[],dataset:{},replaceChildren(...parts){this.children=parts},value:'',style:{},width:1600,clientWidth:640,readyState:1,
 appendChild(x){this.children.push(x)},add(x){this.children.push(x)},scrollIntoView(){},
 getContext:()=>({fillRect(...args){assert(args.every(Number.isFinite))},clearRect(){}}),pause(){}}}
for(let z of h.matchAll(/\sid="([^"]+)"/g))elements[z[1]]=el();
elements.data.textContent=data;
const document={getElementById:id=>elements[id],createElement:el,querySelector:el,addEventListener(){}};
let hashchange;
const env={document,URLSearchParams,location:{hash:''},window:{addEventListener(k,fn){if(k==='hashchange')hashchange=fn}},Option:function(name,val){this.name=name;this.value=val}};
vm.runInNewContext(h.match(/<script>([\s\S]*?)<\/script>/)[1],env,{timeout:3000});
const u=elements,n=rows.length;
assert(document.title.startsWith(source.title||source.id));
assert.equal(u.clock.textContent,'00:00');assert.equal(u.cards.children.length,chapters.length);
if(n>1){u.next.onclick();assert.equal(u.clock.textContent,'00:01');u.prev.onclick();assert.equal(u.clock.textContent,'00:00')}
for(let [i,c] of chapters.entries()){
 u.cards.children[i].onclick();assert.equal(u.clock.textContent,c.clock);
 u.select.value=i;u.select.onchange();assert.equal(u.clock.textContent,c.clock);
}
const candidates=issues.filter(x=>x.candidate);
assert.equal(u.changes.children.length,candidates.length);
for(let [i,c] of u.changes.children.entries()){c.onclick();assert.equal(u.clock.textContent,rows[candidates[i].evidence[0]].clock);assert(u.note.textContent.includes(candidates[i].caption))}
assert.equal(u.checks.children.length,checks.length);
for(let c of u.checks.children){c.onclick();assert.equal(u.sm.hidden,false)}
const text=rows.find(r=>r.asr)?.asr;
if(text){u.search.value=text.trim();u.find.onclick();assert(u.count.textContent.includes('/'))}
assert(h.includes('<video id="movie" src="playback.mp4"'));
assert(!h.includes('<audio '));
assert.equal(fs.statSync(path.join(dir,'playback.mp4')).size,media.bytes);
function sync(t){u.movie.currentTime=t;u.movie.onseeked()}
sync(media.duration-.001);assert.equal(u.clock.textContent,rows[n-1].clock);
env.location.hash='#t=0.25';hashchange();assert.equal(u.movie.currentTime,Math.min(.25,media.duration-.001));
env.location.hash='#audit';hashchange();assert.equal(u.movie.currentTime,Math.min(.25,media.duration-.001));
for(const [t,end,text] of tracks.cues){
 sync(t);assert.equal(u.auto.textContent,text);
 sync(end);assert.equal(u.auto.textContent,tracks.cues.find(c=>c[0]===end)?.[2]||'자막 없음');
}
for(const [start,end] of tracks.turns){
 for(const t of [start,end]){
  sync(t);
  const people=[...new Set(tracks.turns.filter(([a,b])=>a<=t&&t<b).map(x=>x[2]))];
  assert.equal(u.voice.textContent,people.length?'화자 '+people.join(' · '):'화자 미검출');
 }
}
for (let i=0;i<tracks.words.length;i++){
 const [t,end,word]=tracks.words[i];
 if(end<=t || tracks.words[i+1]?.[0]===t)continue;
 sync(t);assert(u.primary.children.some(c=>c.textContent===word));
}
u.movie.onerror();assert.equal(u.reconnect.hidden,false);
u.movie.onloadedmetadata();assert.equal(u.reconnect.hidden,true);
assert.equal(n,summary.frames);
for(let i=0;i<n;i++){
 u.slider.value=i;u.slider.oninput();assert.equal(u.clock.textContent,rows[i].clock);
 assert.equal(u.full.href,rows[i].frame);assert(fs.statSync(path.join(dir,u.full.href)).size>0);
 assert.equal(u.movie.currentTime,i);assert.equal(u.screen.textContent,rows[i].screen||'문자 후보 없음');
 assert(u.yt.href.endsWith('?t='+i));
}
console.log('OK',n,'frames',chapters.length,'chapters',candidates.length,'candidate links',checks.length,'recheck links');
