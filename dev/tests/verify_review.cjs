/* Node DOM smoke test. Pass the trusted output directory of a local run. */
const fs=require('fs'),assert=require('assert/strict'),vm=require('vm'),path=require('path');
const dir=process.argv[2],h=fs.readFileSync(path.join(dir,'review.html'),'utf8');
const data=h.match(/<script id="data" type="application\/json">([\s\S]*?)<\/script>/)[1];
const {rows,chapters,checks,issues,source,summary}=JSON.parse(data);
const elements={};
function el(){return {children:[],value:'',style:{},width:1600,clientWidth:640,readyState:1,
 appendChild(x){this.children.push(x)},add(x){this.children.push(x)},scrollIntoView(){},
 getContext:()=>({fillRect(...args){assert(args.every(Number.isFinite))},clearRect(){}}),pause(){}}}
for(let z of h.matchAll(/\sid="([^"]+)"/g))elements[z[1]]=el();
elements.data.textContent=data;
const document={getElementById:id=>elements[id],createElement:el,querySelector:el,addEventListener(){}};
const env={document,Option:function(name,val){this.name=name;this.value=val}};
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
if(summary.audio_seconds){assert(fs.existsSync(path.join(dir,u.audio.src)));u.audio.currentTime=n-.2;u.audio.ontimeupdate();assert.equal(u.clock.textContent,rows[n-1].clock)}
assert.equal(n,summary.frames);
for(let i=0;i<n;i++){
 u.slider.value=i;u.slider.oninput();assert.equal(u.clock.textContent,rows[i].clock);
 assert.equal(u.still.src,rows[i].frame);assert(fs.statSync(path.join(dir,u.still.src)).size>0);
 assert(u.yt.href.endsWith('?t='+i));
}
console.log('OK',n,'frames',chapters.length,'chapters',candidates.length,'candidate links',checks.length,'recheck links');
