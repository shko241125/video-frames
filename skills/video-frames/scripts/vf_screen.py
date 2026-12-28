"""Read each retained 1 fps still, record source timing, and resume OCR by frame hash."""
from __future__ import annotations
import math, json, sys, io, bisect, os
from pathlib import Path
import av
from PIL import Image, ImageChops, ImageStat
sys.path.insert(0, str(Path(__file__).resolve().parent))
from vf_local import read, save
from ytframes import sha256_of


def recognize(image,language):
    import Vision, Foundation, objc
    with objc.autorelease_pool():
        # Read a lower band, retaining enough height for two-line captions and portrait media.
        w,h=image.size
        top=int(h*(.52 if h>w else .68))
        band=image.crop((0,top,w,h))
        band.thumbnail((1920,900))
        buf=io.BytesIO()
        band.save(buf,format='PNG')
        data=buf.getvalue()
        ns=Foundation.NSData.dataWithBytes_length_(data,len(data))
        req=Vision.VNRecognizeTextRequest.alloc().init()
        req.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
        locales={'ko':'ko-KR','en':'en-US','fr':'fr-FR','es':'es-ES','de':'de-DE','ja':'ja-JP',
                 'zh':'zh-Hans','pt':'pt-BR','it':'it-IT'}
        lang=(language or '').split('-')[0].lower()
        if lang in locales:
            req.setRecognitionLanguages_(list(dict.fromkeys([locales[lang],'en-US'])))
        else:
            req.setAutomaticallyDetectsLanguage_(True)
        req.setUsesLanguageCorrection_(True)
        handler=Vision.VNImageRequestHandler.alloc().initWithData_options_(ns,None)
        ok,err=handler.performRequests_error_([req],None)
        if not ok:
            raise RuntimeError(f'Mac Vision OCR failed. Check local execution permission: {err}')
        boxes=[]
        for obs in req.results() or []:
            candidates=obs.topCandidates_(1)
            if not candidates:continue
            c=candidates[0]
            (x,y),(width,height)=obs.boundingBox()
            boxes.append(dict(x=round(x,4),y=round((1-y-height)*(h-top)/h+top/h,4),w=round(width,4),
                              h=round(height*(h-top)/h,4),p=round(c.confidence(),3),text=str(c.string())))
        return boxes


def caption(boxes):
    # Reject tiny controls, prefer centred, readable text. The original candidates remain available.
    selected=[b for b in boxes if b['p']>=.3 and b['h']>=.022 and b['w']>=.045
              and abs(.5-b['x']-b['w']/2)<.36]
    return ' '.join(b['text'] for b in sorted(selected,key=lambda q:(round(q['y']*32),q['x'])))


def probe_pts(path):
    with av.open(str(path)) as src:
        stream=src.streams.video[0]
        offset=(src.start_time or 0)/av.time_base
        step=1/float(stream.average_rate or 30)
        pts=[]
        end=0
        for packet in src.demux(stream):
            if packet.pts is None:continue
            t=float(packet.pts*stream.time_base)-offset
            pts.append(round(t,6))
            end=max(end,t+(float(packet.duration*stream.time_base) if packet.duration else step))
        if not pts:raise RuntimeError('No video packet timestamps')
        pts.sort()
        return pts,round(end,6),step


def inspect(folder):
    b=folder/'bundle'
    m=read(b/'manifest.json')
    pts,end,step=probe_pts(folder/read(folder/'source.json')['video'])
    n=math.ceil(end-1e-5)
    frames=m['frames']
    seen=[x['t'] for x in frames]
    missing=sorted(set(range(n))-set(seen))
    if seen!=list(range(len(frames))) or any(x['tick']!=i for i,x in enumerate(frames)):
        raise RuntimeError('Non-contiguous 1fps manifest')
    out=folder/'screen.jsonl'
    cache={}
    if out.exists():
        with out.open() as stream:
            for line in stream:
                try:
                    r=json.loads(line)
                    cache[r['t']]=r
                except ValueError:
                    break
    # A checkpoint contains a whole JSON line or nothing. Keep completed work on interruptions.
    temp=folder/'screen.partial'
    if temp.exists():
        with temp.open() as stream:
            for line in stream:
                try:
                    r=json.loads(line)
                    cache[r['t']]=r
                except ValueError:
                    break
    hits=0
    previous=None
    errors=[]
    with temp.open('w') as stream:
        for t,item in enumerate(frames):
            path=b/item['file']
            digest=sha256_of(path)
            if digest!=m['files'][item['file']]['sha256']:
                raise RuntimeError(f'Frame hash mismatch at {t}')
            idx=bisect.bisect_right(pts,t+1e-6)-1
            src_pts=pts[idx] if idx>=0 else pts[0]
            if abs(src_pts-t)>max(step*1.5,.08):
                errors.append(t)
            with Image.open(path) as image:
                image.load()
                gray=image.convert('L').resize((96,54),Image.Resampling.BOX)
                delta=ImageStat.Stat(ImageChops.difference(gray,previous)).mean[0] if previous else 0
                previous=gray
                prior=cache.get(t,{})
                boxes=prior['boxes'] if prior.get('sha256')==digest else recognize(image,m['source'].get('language'))
            line=caption(boxes)
            hits+=bool(line)
            row=dict(t=t,frame='bundle/'+item['file'],sha256=digest,delta=round(delta,2),score=item['score'],
                     source_pts=src_pts,boxes=boxes,screen=line)
            stream.write(json.dumps(row,ensure_ascii=False)+'\n')
            stream.flush()
            if t%100==0:print('OCR',t+1,'/',len(frames))
    os.replace(temp,out)
    proxy_count=None
    if m['proxy']['available']:
        with av.open(str(b/'proxy.mp4')) as video:
            proxy_count=sum(1 for _ in video.decode(video=0))
    declared=m['source'].get('duration')
    save(folder/'video_check.json',dict(video_end=end,source_packets=len(pts),expected=n,
        sampled=len(frames),ocr_frames=len(frames),ocr_candidates=hits,missing=missing,
        extra=sorted(set(seen)-set(range(n))),source_gaps=errors,proxy_frames=proxy_count,
        truncated=bool(declared and declared-end>2),time_basis='last source packet PTS at or before each tick'))


if __name__=='__main__':
    inspect(Path(sys.argv[1]))
