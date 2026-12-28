import sys; sys.path.insert(0,__import__("os").path.dirname(__import__("os").path.abspath(__file__))+"/../../skills/video-frames/scripts"); import vf_focus as f, numpy as np
P=lambda t:[(t.split()[i],s) for i,s in f.pointing_words(t.split())]
for t,want in (("So here we go.",[]),("There is a node",[]),("over there, you see",[("there,",2)]),("Same thing over here.",[("here.",2)]),("Those of you who know",[]),
 ("this video explains",[("this",1)]),("I think that this one",[("this",2)]),("tangent to that.",[("that.",1)]),("we know that x",[]),("There’s one",[]),
 ("여기 이 부분을 보면",[("여기",2),("이",2)]),("이게 핵심인데",[("이게",1)]),("이 함수는 그냥",[]),("저는 이 강의를",[]),("이쪽에 있는 그래프",[("이쪽에",2)]),("얘는 상수예요",[("얘는",2)]),("이부분이 중요",[("이부분이",2)]),("이유는 저것 때문",[("저것",2)]),("이야기를 여기까지",[("여기까지",2)]),("얘기를 하면",[]),("얘네들은",[("얘네들은",2)]),("이미 이점은",[])):
    g=P(t); print("ok " if g==want else "BAD",t,g)
bad={"pointer":{"available":True,"moves":"1,0.5,0.5;x,y,z;2,9,9;nan,0.1,0.1;3,0.2;4,0.1,inf;5,0.25,0.75"}}; print(f.pointer_moves(bad)); print(f.pointer_moves({"pointer":[1]}),f.pointer_moves({"pointer":{"available":True,"moves":5}}),f.pointer_moves({}))
# known answers for the sound: tones of a known pitch and level
r=16000; t=np.arange(r*2)/r; sig=lambda hz,a:a*sum(np.sin(2*np.pi*hz*k*t)/k for k in range(1,6)).astype(np.float32)
db,p=f.loudness_and_pitch(np.concatenate([sig(110,.05),sig(220,.05),sig(110,.1)])); s=lambda x,i:np.nanmedian(x[i*100+10:i*100+85])
print("octave",round(s(p,1)-s(p,0),2),"want 12 | louder",round(s(db,2)-s(db,0),2),"want 6.02 | same pitch",round(s(p,2)-s(p,0),2))
import re
for x in ("이게 핵심입니다","시험에 꼭 나와요","꼭대기에","This is the key point","keyboard","정리하면 이렇습니다","중요한 건"): print(x,[m.group(0) for c in f.CUES for m in c.finditer(x)])
