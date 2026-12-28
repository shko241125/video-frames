// A single media clock drives continuous playback, native seeking and report links.
function attachPlayer({video, rows, tracks, media, drawSecond, start=0, mode=()=>2}) {
 const get=id=>document.getElementById(id);
 const limit=t=>Math.min(rows.length-1, Math.max(0,Math.floor(t)));
 const linkTime=()=>new URLSearchParams(location.hash.slice(1)).get('t');
 const span=(group,t)=>{
   let a=0,b=group.length;
   while(a<b){const m=(a+b)>>1;if(group[m][0]<=t)a=m+1;else b=m}
   return a-1;
 };
 const label=media.width+'×'+media.height+' · '+media.fps+'fps · 분석 1fps'+(media.audio?'':' · 무음');
 let pending=0, lastKey='', localURL='', callback=null;
 let lastTurn=-1, lastCue=-2, lastWord=null, previousMode=-1;
 const show=(node,value)=>{if(node.textContent!==value)node.textContent=value};
 function speech(t){
   const i=span(tracks.words,t);
   const active=i>=0 && t<tracks.words[i][1];
   const nearby=i>=0 && t<tracks.words[i][1]+.75;
   const key=i*3+Number(active)+Number(nearby);
   if(key===lastWord)return;
   lastWord=key;
   const box=get('primary');
   if(!nearby){
     show(box,'전사 없음');return;
   }
   const parts=[];
   for(let j=Math.max(0,i-4); j<=Math.min(i+4,tracks.words.length-1); j++){
     const [time,,word]=tracks.words[j];
     if(Math.abs(time-tracks.words[i][0])>3)continue;
     const item=document.createElement(active&&j===i?'mark':'span');
     item.textContent=word;parts.push(item,' ');
   }
   box.replaceChildren(...parts);
 }
 function paint(seconds,force=false) {
   const t=limit(seconds), m=mode(), key=t+':'+m;
   if(force || lastKey!==key){
     lastKey=key;
     drawSecond(t);
     get('movie').dataset.tick=String(t);
   }
   if(m!==previousMode){lastCue=-2;lastWord=null;lastTurn=-1;previousMode=m}
   if(m>=1) {
     const i=span(tracks.cues,seconds);
     const current=i>=0 && seconds<tracks.cues[i][1]?i:-1;
     if(current!==lastCue){
       lastCue=current;
       show(get('auto'),current<0?'자막 없음':tracks.cues[current][2]);
     }
   }
   if(m===2){
     speech(seconds);
     const active=[...new Set(tracks.turns.filter(([a,b])=>a<=seconds&&seconds<b).map(x=>x[2]))].join(' · ');
     if(active!==lastTurn){
       lastTurn=active;
       show(get('voice'),!media.audio?'오디오 트랙 없음':active?'화자 '+active:'화자 미검출');
     }
   }
 }
 function seek(value) {
   const seconds=Number(value);
   if(!Number.isFinite(seconds))return;
   pending=Math.max(0, Math.min(media.duration-.001,seconds));
   if(video.readyState && !video.error)video.currentTime=pending;
   paint(pending,true);
 }
 function diagnostics(){
   const quality=video.getVideoPlaybackQuality?.();
   show(get('toggle'),video.paused?'재생':'일시정지');
   show(get('health'),(video.paused?'정지':'재생 중')+' · '+video.currentTime.toFixed(3)+'초 · '+
     video.videoWidth+'×'+video.videoHeight+(quality?' · 누적 '+quality.totalVideoFrames+'프레임 · 손실 '+quality.droppedVideoFrames+'장':''));
 }
 get('toggle').onclick=()=>{
   if(video.error)return fail();
   if(video.paused)video.play().catch(e=>{if(e.name!=='AbortError')fail('재생할 수 없습니다. 동영상의 기본 재생 버튼을 확인하세요.')});
   else video.pause();
 };
 function sync(){
   if(video.readyState && !video.error){pending=video.currentTime;paint(pending)}
 }
 function frame(){
   callback=null;
   if(!video.paused && !video.ended){
     sync();
     callback=video.requestVideoFrameCallback?video.requestVideoFrameCallback(frame):requestAnimationFrame(frame);
   }
 }
 function ready(){
   if(localURL && Math.abs(video.duration-media.duration)>1){
     video.pause();video.removeAttribute('src');video.load();
     fail('재생 시간이 다릅니다. 이 보고서와 함께 저장한 MP4를 선택해 주세요.');
     return;
   }
   get('reconnect').hidden=true;
   show(get('mediaInfo'),label);
   seek(pending);
 }
 function fail(message){
   show(get('health'),'재생 파일을 확인하세요.');
   show(get('mediaInfo'),'영상 연결 필요 · 분석 1fps');
   get('reconnect').hidden=false;
   show(get('mediaProblem'),message || '미리보기가 동영상을 읽지 못했습니다. 로컬 미리보기 주소를 열거나 아래에서 MP4를 선택하세요. 분석 시각은 계속 탐색할 수 있습니다.');
 }
 get('chooseMedia').onchange=e=>{
   const file=e.target.files[0];
   if(!file)return;
   if(file.size!==media.bytes){
     fail('파일 크기가 다릅니다. 보고서에 맞는 playback.mp4를 선택해 주세요.');
     e.target.value='';return;
   }
   if(localURL)URL.revokeObjectURL(localURL);
   localURL=URL.createObjectURL(file);
   video.src=localURL;video.load();e.target.value='';
 };
 video.onloadedmetadata=ready;
 video.onerror=()=>fail();
 video.onseeking=video.onseeked=video.ontimeupdate=video.onended=video.onpause=video.onloadeddata=()=>{sync();diagnostics()};
 video.onplaying=()=>{diagnostics();if(callback===null)frame()};
 window.addEventListener('hashchange',()=>{const t=linkTime();if(t!==null)seek(t)});
 show(get('mediaInfo'),label);
 seek(linkTime()??start);
 if(video.error)fail();
 return {seek,refresh:()=>paint(pending,true)};
}
