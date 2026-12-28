"""Local video-frames timeline, audio checks, and review exports."""
from __future__ import annotations
import csv
import json
import math
import re
import sys
import wave
from pathlib import Path
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parent))
import vf_playback as playback
from vf_local import read, save, HERE, VERSION
from vf_compare import Track, flatten, differences, compare_windows, review_ranges, clean, contains
from vf_bundle import decode_audio
from vf_sound import spoken_words, who_said


def clock(t):
    t=int(t)
    return f'{t//60:02}:{t%60:02}'


def stamp(t):
    ms=round(t*1000)
    return f'{ms//3600000:02}:{ms//60000%60:02}:{ms//1000%60:02},{ms%1000:03}'


def sound(folder,bundle,meta):
    if not meta.get('available'):return None,[]
    from faster_whisper.vad import VadOptions, get_speech_timestamps
    x=decode_audio(bundle/meta['file'],0,None)
    with wave.open(str(folder/'original.wav'),'wb') as output:
        output.setparams((1,2,16000,0,'NONE','NONE'))
        output.writeframes(np.clip(x*32768,-32768,32767).astype('<i2').tobytes())
    opt=VadOptions(threshold=.5,neg_threshold=.35,min_speech_duration_ms=180,
                   min_silence_duration_ms=320,max_speech_duration_s=28,speech_pad_ms=0)
    vad=[[q['start']/16000,q['end']/16000] for q in get_speech_timestamps(x,opt)]
    return x,vad


def second_pass(folder,small,lang,x,ranges,primary,events):
    if not ranges:return []
    from faster_whisper import WhisperModel
    model=None
    path=folder/'recheck.json'
    prior={(v['start'],v['end']):v for v in read(path)} if path.is_file() else {}
    for i,row in enumerate(ranges):
        t,u=row['start'],row['end']
        cached=prior.get((t,u),{})
        if 'small' in cached and cached.get('primary')==primary.phrase(t,u):
            row['small']=cached['small']
        else:
            if model is None:
                model=WhisperModel(str(small),device='cpu',compute_type='int8',cpu_threads=4,local_files_only=True)
            parts,_=model.transcribe(x[round(t*16000):round(u*16000)],language=lang,beam_size=5,
                vad_filter=False,condition_on_previous_text=False,temperature=0,word_timestamps=True)
            row['small']=' '.join(seg.text.strip() for seg in parts)
        row['primary']=primary.phrase(t,u)
        save(path,ranges[:i+1])
        if i%5==0:print('Whisper small',i+1,'/',len(ranges))
    for ev in events:
        matches=[v for v in ranges if v['start']<=ev['t']<v['end']]
        if not matches:continue
        alt=clean(matches[0]['small'])
        def supports(key):
            return bool(ev[key] and ((len(ev[key])>=3 and contains(alt,ev[key])) or
                        (len(ev[key+'_context'])>=4 and contains(alt,ev[key+'_context']))))
        ev['small_support']=[key for key in ('asr','caption') if supports(key)]
    return ranges


def activity(n,segments):
    result=[0.0]*n
    for left,right,*_ in segments:
        for t in range(max(0,int(left)),min(n,math.ceil(right))):
            result[t]=round(result[t]+max(0,min(right,t+1)-max(left,t)),4)
    return result


def cell(value):
    if isinstance(value,list):value=', '.join(map(str,value))
    if isinstance(value,str) and value.lstrip().startswith(('=','+','-','@')):
        return "'"+value
    return value


def speaker_boundaries(segs,owners):
    """A speaker change inside one ASR segment deserves a second listen."""
    found=[]
    offset=0
    for seg in segs:
        group=spoken_words([seg])
        labels=owners[offset:offset+len(group)]
        offset+=len(group)
        for i in range(1,len(group)):
            a,b=labels[i-1:i+1]
            if a and b and a!=b:
                found.append(dict(t=group[i-1][0],next_t=group[i][0],left=group[i-1][2],
                                  right=group[i][2],before=a,after=b))
    return found


def caption_cues(subs,duration):
    """Keep the YouTube track separate from speech.srt. Coalesce shared start times."""
    blocks=[]
    for seg in sorted(subs,key=lambda s:s['t']):
        start=max(0,round(seg['t']*1000))
        text=' '.join(seg['text'].split())
        if not text or start>=round(duration*1000):
            continue
        end=max(start+1,round((seg['t']+(seg.get('d') or 2))*1000))
        if blocks and start==blocks[-1][0]:
            blocks[-1][1]=max(end,blocks[-1][1])
            blocks[-1][2]+=' '+text
        else:
            blocks.append([start,end,text])
    for i,block in enumerate(blocks):
        limit=blocks[i+1][0] if i+1<len(blocks) else round(duration*1000)
        block[1]=min(block[1],limit)
    return blocks


def export_captions(path,subs,duration):
    blocks=caption_cues(subs,duration)
    with path.open('w',encoding='utf-8-sig') as out:
        for n,(start,stop,text) in enumerate(blocks,1):
            out.write(f"{n}\n{stamp(start/1000)} --> {stamp(stop/1000)}\n{text}\n\n")
    return len(blocks)


def render(folder,source,summary,rows,chapters,issues,checks,notes):
    template=(HERE.parent/'assets'/'review.html').read_text()
    data=dict(source=source,summary=summary,rows=rows,chapters=chapters,issues=issues,checks=checks,notes=notes)
    poster=''
    if rows:
        media=playback.prepare(folder)
        subfile=folder/'bundle/transcript.json'
        duration=read(folder/'video_check.json')['video_end']
        cues=caption_cues(read(subfile),duration) if subfile.is_file() else []
        tracks=playback.timeline(folder,cues,duration)
        data.update(media=media,tracks=tracks,thumbs=[
            playback.thumbnail(folder/rows[c['start']]['frame']) for c in chapters])
        poster=playback.thumbnail(folder/rows[0]['frame'],720)
    playback.publish(folder/'review.html',template,data,poster)


def reports(folder,small):
    b=folder/'bundle'
    m=read(b/'manifest.json')
    src=m['source']
    film=read(folder/'video_check.json')
    has_audio=bool(m['audio']['available'])
    asr=read(b/'asr.json') if has_audio and (b/'asr.json').exists() else dict(segments=[],lang=None)
    segs=asr['segments']
    primary=Track(flatten(segs))
    turns=read(b/'speakers.json')['turns'] if has_audio and (b/'speakers.json').is_file() else []
    subs=read(b/'transcript.json') if (b/'transcript.json').is_file() else []
    captions=Track(flatten(subs))
    with (folder/'screen.jsonl').open() as fin:
        rows=[{k:v for k,v in json.loads(line).items() if k not in ('sha256','boxes')} for line in fin]
    n=len(rows)
    if [r['t'] for r in rows]!=list(range(n)) or not n or n!=len(m['frames']):
        raise RuntimeError('Non-contiguous OCR results.')
    if any(r['frame']!='bundle/'+fr['file'] for r,fr in zip(rows,m['frames'])):
        raise RuntimeError('OCR result and frame names do not match.')
    exported=export_captions(folder/'youtube.srt',subs,film['video_end']) if subs else 0
    comparable=bool(primary.words and captions.words)
    issues=differences(primary.words,captions.words,rows)
    compare_windows(primary.words,captions.words,rows)
    x,vad=sound(folder,b,m['audio'])
    save(folder/'vad.json',vad)
    seconds=len(x)/16000 if x is not None else 0
    wtimes=spoken_words(segs)
    owners=who_said(wtimes,turns)
    boundaries=speaker_boundaries(segs,owners)
    save(folder/'speaker_boundaries.json',boundaries)
    ranges=review_ranges(primary.words,issues,rows,seconds,boundaries)
    checks=second_pass(folder,small,asr['lang'],x,ranges,primary,issues)
    save(folder/'recheck.json',checks)
    save(folder/'differences.json',issues)
    candidates=[i for i in issues if i['candidate']]
    save(folder/'candidates.json',candidates)
    speaker_times=[set() for _ in rows]
    for start,end,k in turns:
        for t in range(max(0,int(start)),min(n,math.ceil(end))):speaker_times[t].add(k)
    ts=activity(n,vad)
    save(folder/'words.json',[dict(start=t,estimated_end=u,word=w,speaker=k)
                               for (t,u,w),k in zip(wtimes,owners)])
    chapters=src.get('chapters') or []
    chapters=[dict(t=c['t'],title=c['title']) for c in chapters if 0<=c['t']<n]
    if not chapters or chapters[0]['t']>0:chapters.insert(0,dict(t=0,title='시작'))
    for j,ch in enumerate(chapters):
        ch['start']=int(ch['t'])
        ch['end']=int(chapters[j+1]['t']) if j+1<len(chapters) else n
        ch['clock']=clock(ch['start'])
        ch['frames']=ch['end']-ch['start']
        ch['first_words']=primary.phrase(ch['start'],min(ch['start']+10,ch['end']))
        if not ch['first_words']:
            preview=captions.phrase(ch['start'],min(ch['start']+10,ch['end']))
            if preview:ch['first_words']='[YouTube] '+preview
        ch['candidate_frames']=[s['t'] for s in sorted(rows[ch['start']:ch['end']],key=lambda a:-a['delta'])[:4]]
    save(folder/'chapters.json',chapters)
    j=0
    with (folder/'timeline.jsonl').open('w') as js,(folder/'timeline.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.writer(f)
        keys='t clock frame source_pts chapter delta dbfs voice vad_sec asr yt screen screen_asr screen_yt low'.split()
        writer.writerow(keys)
        for t,row in enumerate(rows):
            while j+1<len(chapters) and chapters[j+1]['start']<=t:j+=1
            samples=x[t*16000:(t+1)*16000] if x is not None else []
            db=round(10*math.log10(max(1e-12,float(np.mean(samples**2)))),2) if len(samples) else None
            row.update(clock=clock(t),chapter_index=j,chapter=chapters[j]['title'],dbfs=db,
                voice=sorted(speaker_times[t]),vad_sec=ts[t],asr=primary.phrase(t,t+1),yt=captions.phrase(t,t+1),
                low=[w[1] for w in primary.between(t,t+1) if len(w)>2 and w[2]<.55])
            js.write(json.dumps(row,ensure_ascii=False)+'\n')
            writer.writerow([cell(row[k]) for k in keys])
    raw=[]
    srt=[]
    for index,seg in enumerate(segs):
        t=seg['t']
        end=max(t+.001,min(seg['t']+seg['d'],segs[index+1]['t'] if index+1<len(segs) else seconds))
        raw.append(f"[{clock(t)}] {seg['text']}")
        srt.append(f"{index+1}\n{stamp(t)} --> {stamp(end)}\n{seg['text']}\n")
    (folder/'speech.txt').write_text('\n'.join(raw)+'\n')
    (folder/'speech.srt').write_text('\n'.join(srt)+'\n',encoding='utf-8-sig')
    if not (folder/'dialogue.txt').exists():(folder/'dialogue.txt').write_text('음성 트랙이 없습니다.\n')
    summary=dict(frames=n,expected=film['expected'],audio_seconds=round(seconds,3),language=asr['lang'],
        asr_segments=len(segs),words=len(primary.words),vad=len(vad),vad_with_words=sum(
            bool(primary.between(t-.3,u+.3)) for t,u in vad),turns=len(turns),speakers=len({k for _,_,k in turns}),
        caption_type=m['transcript'].get('kind'),caption_language=m['transcript'].get('lang'),
        captions=len(subs),ocr_frames=film['ocr_frames'],ocr_candidates=film['ocr_candidates'],
        low_confidence=sum(len(w)>2 and w[2]<.55 for w in primary.words),rechecks=len(checks),
        differences=len(issues),candidates=len(candidates),publisher_chapters=len(src.get('chapters',[])),
        speaker_boundaries=len(boundaries),unassigned_words=owners.count(None))
    summary.update(audio_track=has_audio,caption_cues=exported,
                   comparison_available=comparable,
                   speech_status='no_audio_track' if not has_audio else
                                 'transcribed' if segs else 'no_transcript')
    notes=[]
    if film['missing'] or film['extra'] or film['source_gaps'] or film['truncated']:
        notes.append('프레임 시각이나 길이를 확인하세요. video_check.json에 상세 기록이 있습니다.')
    if film['proxy_frames'] is not None and film['proxy_frames']!=n:notes.append('프록시 프레임 수가 일치하지 않습니다.')
    if x is None:notes.append('오디오 트랙이 없습니다.')
    elif not segs:notes.append('음성을 전사하지 못했습니다.')
    if seconds and abs(seconds-film['video_end'])>2:notes.append('음성과 영상 길이가 2초 이상 다릅니다.')
    if has_audio and not turns:notes.append('검출한 화자가 없습니다.')
    if not subs:notes.append('원어 자막을 확보하지 못해 YouTube와의 문구 대조는 생략했습니다.')
    elif summary['caption_type']!='auto':notes.append('자동 자막이 없어 게시자 자막을 사용했습니다.')
    if not film['ocr_candidates']:notes.append('화면 하단에서 판독할 자막 후보를 찾지 못했습니다.')
    if not comparable:
        notes.append('원음 전사와 YouTube 자막의 대조가 불가능합니다. 차이와 교정 후보 수를 일치율로 해석하지 마세요.')
    status='partial' if notes else 'complete'
    save(folder/'report.json',dict(version=VERSION,status=status,source=src,summary=summary,video=film,notes=notes))
    title=re.sub(r'[\r\n<>\[\]]',' ',str(src.get('title') or src['id']))
    links=['[검토 화면](review.html)','[재생용 MP4](playback.mp4)','[시간축](timeline.csv)']
    if segs:links.extend(['[원문](speech.txt)','[전사 SRT](speech.srt)'])
    if segs and turns:links.append('[화자별 전사](dialogue.txt)')
    if exported:links.append('[YouTube 자막 SRT](youtube.srt)')
    md=[f'# {title}','',' · '.join(links),'',
        f"영상 {film['expected']}개 정수 초 중 {n}장을 보관했습니다. OCR을 {film['ocr_frames']}장에 실행해 {film['ocr_candidates']}장에서 하단 문자 후보를 얻었습니다.",
        (f"Whisper 전사 {len(segs)}구간, 단어 시각 {len(primary.words)}개, 추정 화자 {summary['speakers']}명과 발화 {len(turns)}구간입니다."
         if segs else "원음 전사가 없습니다. 사용 가능한 화면과 자막을 확인하세요."),
        (f"YouTube 자막 {len(subs)}개와 대조해 {len(issues)}개 차이를 표시했습니다." if comparable
         else f"YouTube 자막 {len(subs)}개를 확보했습니다. 전사와의 대조는 생략했습니다."),
        *([f"모델을 바꿔 {len(checks)}구간을 다시 전사했습니다."] if checks else []),
        '',*['- '+note for note in notes],'','## 화면이 자막 쪽을 지지하는 후보','',
        '이름·숫자·단위와 표기 차이에 주의하세요. 자동 대조는 정답 판정이 아니며 원문은 보존했습니다.','']
    if not comparable:
        md=md[:md.index('## 화면이 자막 쪽을 지지하는 후보')]
    for item in candidates:
        t=item['evidence'][0]
        md.append(f"- [{clock(item['t'])}]({rows[t]['frame']})  {item['asr']} → {item['caption']} · 화면 {clock(t)}")
    if comparable and not candidates:md.append('조건에 맞는 후보가 없습니다.')
    if boundaries:
        md.extend(['','## 한 전사 구간 안에서 화자가 바뀐 지점','',
                   '단어 시각에 따라 화자 배정이 달라질 수 있습니다. 원음과 재전사를 확인하세요.',''])
        for event in boundaries:
            md.append(f"- {clock(event['t'])} 부근 · {event['before']} → {event['after']}")
    md.extend(['','[전체 차이](differences.json) · [재전사](recheck.json) · [근거와 측정값](report.json)'])
    (folder/'comparison.md').write_text('\n'.join(md)+'\n')
    render(folder,src,summary,rows,chapters,issues,checks,notes)


if __name__=='__main__':
    reports(Path(sys.argv[1]),Path(sys.argv[2]))
