const $=k=>document.getElementById(k);
const {rows,checks,proof,tracks,media,initial,frameRoot}=JSON.parse($('data').textContent);
const movie=$('movie'), tabs=[0,1,2].map(i=>$('m'+i)), buttons=[];
let pos=initial, mode=2, wasMuted=movie.muted;
function show(t){
 pos=t;
 const r=rows[pos],title=proof.find(x=>x[0]===pos);
 $('tick').value=pos;$('clock').textContent=r.clock;
 $('full').href=frameRoot+r.frame;
 $('screen').textContent=r.screen||'이 시각에 판독된 하단 문자가 없습니다.';
 $('ytBox').hidden=mode<1;$('asrBox').hidden=mode<2;
 const entry=checks.find(c=>pos<c.end&&pos+1>c.start);
 $('checkBox').hidden=!entry;$('alt').textContent=entry?entry.small:'';
 $('note').textContent=mode===0?'이 조건에서는 화면과 OCR만 확인할 수 있습니다.':mode===1?'원음 재생을 끄고 YouTube 자막과 화면을 대조합니다.':title?title[2]:'해당 시점의 원음과 전사, 화면을 비교해 보세요.';
 tabs.forEach((el,i)=>el.setAttribute('aria-pressed',String(mode===i)));
 buttons.forEach((el,i)=>el.setAttribute('aria-pressed',String(proof[i][0]===pos)));
}
movie.onvolumechange=()=>{if(mode<2 && !movie.muted)movie.muted=true};
tabs.forEach((b,i)=>b.onclick=()=>{
 if(mode===2)wasMuted=movie.muted;
 mode=i;
 movie.muted=mode<2 || wasMuted;
 player.refresh();
});
proof.forEach(([t,label])=>{
 const b=document.createElement('button');b.textContent=rows[t].clock+' · '+label;
 b.onclick=()=>player.seek(t);buttons.push(b);$('examples').appendChild(b);
});
$('prev').onclick=()=>player.seek(pos-1);$('next').onclick=()=>player.seek(pos+1);
$('tick').max=rows.length-1;
$('tick').oninput=e=>player.seek(e.target.value);
const player=attachPlayer({video:movie,rows,tracks,media,drawSecond:show,start:initial,mode:()=>mode});
