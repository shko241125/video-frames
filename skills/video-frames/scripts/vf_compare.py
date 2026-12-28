"""Align speech and captions at character level inside short time windows.

A caption is corroborating evidence, not a reference transcript. Proposed readings
are separate from the original, even when both captions and OCR support them.
"""
from __future__ import annotations
import bisect
import re
import unicodedata
from difflib import SequenceMatcher


NUMBER = re.compile(r'[+-]?\d+(?:\.\d+)*')


def clean(text):
    text=unicodedata.normalize('NFKC',text).casefold().replace('−','-')
    def keep(i,ch):
        if ch.isalnum() or ch=='%':return True
        if i+1==len(text) or not text[i+1].isdecimal():return False
        return ch in '+-' or (ch=='.' and i>0 and text[i-1].isdecimal())
    return ''.join(ch for i,ch in enumerate(text) if keep(i,ch))


def contains(text,fragment):
    """Do not count 20일 as evidence for 120일, -20일, or 1.20일."""
    if not fragment or fragment not in text:return False
    head=r'(?<![0-9.+-])' if fragment[0].isdecimal() else ''
    tail=r'(?![0-9.])' if fragment[-1].isdecimal() else ''
    return bool(re.search(head+re.escape(fragment)+tail,text))


def flatten(segments):
    return sorted((w for seg in segments for w in (seg.get('w') or [[seg['t'],seg['text']]])),key=lambda x:x[0])


def indexed(words):
    chars=[]
    owner=[]
    for index,item in enumerate(words):
        part=clean(item[1])
        chars.append(part)
        owner.extend([index]*len(part))
    return ''.join(chars),owner


class Track:
    def __init__(self,words):
        self.words=words
        self.times=[w[0] for w in words]

    def between(self,a,b):
        return self.words[bisect.bisect_left(self.times,a):bisect.bisect_left(self.times,b)]

    def phrase(self,a,b):
        return ' '.join(w[1] for w in self.between(a,b))


def differences(primary, captions, frames):
    """Anchor on equal neighbours, reject matches far apart in time and ignore punctuation."""
    if not primary or not captions:
        return []
    a,b=Track(primary),Track(captions)
    results=[]
    for base in range(0,int(a.times[-1])+1,40):
        left=a.between(base-6,base+46)
        right=b.between(base-8,base+48)
        x,xi=indexed(left)
        y,yi=indexed(right)
        if not x or not y:continue
        ops=SequenceMatcher(None,x,y,autojunk=False).get_opcodes()
        for k,(kind,i,j,m,n) in enumerate(ops):
            if kind=='equal':continue
            anchor=xi[min(i,len(x)-1)]
            when=left[anchor][0]
            if not (base<=when<base+40):continue
            if abs(right[yi[min(m,len(y)-1)]][0]-when)>3.5:continue
            # Extend to a word boundary on the ASR side only when the neighbouring
            # characters match. Requiring context avoids proposing isolated digits.
            pre=ops[k-1][2]-ops[k-1][1] if k else 0
            post=ops[k+1][2]-ops[k+1][1] if k+1<len(ops) else 0
            l=min(pre,i-bisect.bisect_left(xi,anchor)) if i<len(x) else 0
            r=min(post,bisect.bisect_right(xi,xi[j-1])-j) if j else min(post,bisect.bisect_right(xi,anchor))
            if i==j and j<len(x) and x[j].isdecimal():
                r=max(r,min(post,bisect.bisect_right(xi,anchor)-j))
            old=x[i-l:j+r]
            new=y[m-l:n+r]
            if old==new:continue
            context_l=min(pre, max(2,l))
            context_r=min(post,max(2,r))
            patch=y[m-context_l:n+context_r]
            original=x[i-context_l:j+context_r]
            near=range(max(0,int(when)-2),min(len(frames),int(when)+4))
            def confirmed(token,full,screen):
                if not token or not contains(screen,token):return False
                if len(token)>=4:return True
                if len(full)>=4 and contains(screen,full):return True
                # At a caption boundary the previous phrase may have disappeared.
                return any(len(part)>=3 and contains(screen,part) and token in part
                           for part in (full[context_l-l:],full[:len(full)-context_r+r]))
            support=[]
            contrary=[]
            for frame in near:
                screen=clean(frames[frame]['screen'])
                if confirmed(new,patch,screen):support.append(frame)
                if confirmed(old,original,screen):contrary.append(frame)
            vote=('both' if support and contrary else 'caption' if support else
                  'asr' if contrary else 'unresolved')
            numeric=bool(re.search(r'\d',x[i:j]+y[m:n]) or
                         NUMBER.findall(old)!=NUMBER.findall(new))
            switched=bool(re.search('[a-z]',old))!=bool(re.search('[a-z]',new))
            candidate=bool(not switched and kind=='replace' and vote=='caption' and old and new and
                           min(pre,post)>=1 and len(old)<=32 and len(new)<=32)
            results.append(dict(t=when,asr=old,caption=new,asr_context=original,
                caption_context=patch,screen_support=vote,evidence=support or contrary,
                numeric=numeric,candidate=candidate,
                reason='number' if numeric else 'spelling' if switched else 'text'))
    return results


def review_ranges(words, diffs, frames, length, boundaries=()):
    """Always include low confidence words. Add disputed numbers and screen evidence."""
    events=[(w[0],'confidence') for w in words if len(w)>2 and w[2]<.55]
    events.extend((item['t'],'speaker-boundary') for item in boundaries)
    for d in diffs:
        if d['numeric'] or d['candidate']:
            events.append((d['t'],'number' if d['numeric'] else 'caption+screen'))
    # With no caption track, inspect spoken numbers contradicted by visible quantities.
    for t,word,*_ in words:
        nums=NUMBER.findall(clean(word))
        if not nums:continue
        screen=' '.join(f['screen'] for f in frames[max(0,int(t)-1):int(t)+3])
        shown=NUMBER.findall(clean(screen))
        if shown and set(nums)-set(shown):events.append((t,'screen-number'))
    groups=[]
    for t,reason in sorted(set(events)):
        start,end=max(0,round(t-4,3)),min(length,round(t+4,3))
        if end<=start:continue
        if not groups or start>groups[-1]['end']+1 or end-groups[-1]['start']>26:
            groups.append(dict(start=start,end=end,flags=[]))
        current=groups[-1]
        current['end']=max(current['end'],end)
        current['flags'].append([t,reason])
    return groups


def compare_windows(primary,captions,frames):
    """For each OCR line retain separate speech and caption agreement; no fabricated CER."""
    def similarity(visible,text):
        if not visible or not text:return None
        matcher=SequenceMatcher(None,visible,clean(text),autojunk=False)
        return round(sum(block.size for block in matcher.get_matching_blocks())/len(visible),3)
    a,b=Track(primary),Track(captions)
    for frame in frames:
        t=frame['t']
        visible=clean(frame['screen'])
        frame['screen_asr']=similarity(visible,a.phrase(t-4,t+5))
        frame['screen_yt']=similarity(visible,b.phrase(t-4,t+5))
