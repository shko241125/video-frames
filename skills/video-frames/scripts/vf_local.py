"""Single-URL Mac analysis. Each video has a private, resumable output directory."""
from __future__ import annotations
import argparse
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.parse import parse_qs, urlsplit

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ytframes as yt
import vf_bundle
import vf_sound
import vf_playback

MODELS = {"large": "mobiuslabsgmbh--faster-whisper-large-v3-turbo", "small": "Systran--faster-whisper-small"}
VERSION = yt.__version__
# Original 3.8.0 bundles and audio models have the same format and parameters.
COMPATIBLE = {'3.8.0', '3.8.1', '3.9.0', VERSION}
REVIEW_FORMAT = 4
REVIEW_FILES = ('playback.mp4','playback.json','report.json','review.html','timeline.jsonl','timeline.csv','comparison.md',
                'speech.srt','speech.txt','dialogue.txt','chapters.json','vad.json',
                'recheck.json','differences.json','candidates.json','words.json','speaker_boundaries.json')


def canonical(url):
    u = urlsplit(url.strip() if '://' in url else 'https://' + url.strip())
    video = ''
    host = u.netloc.lower()
    path = u.path.strip('/')
    if host in {'youtu.be','www.youtu.be'}:
        video = path
    elif host in {'www.youtube.com','youtube.com','m.youtube.com','music.youtube.com',
                  'youtube-nocookie.com','www.youtube-nocookie.com'}:
        if path == 'watch':
            ids = parse_qs(u.query).get('v', [])
            video = ids[0] if len(ids) == 1 else ''
        elif path.split('/')[0] in {'shorts','live','embed','v'} and '/' in path:
            video = path.split('/',1)[1]
    if u.scheme not in {'https','http'} or not re.fullmatch(r'[A-Za-z0-9_-]{11}',video):
        raise ValueError('단일 YouTube 영상 주소가 필요합니다.')
    return video, 'https://www.youtube.com/watch?v=' + video


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def save(path, data):
    tmp = path.with_suffix(path.suffix+'.new')
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False),encoding='utf-8')
    tmp.replace(path)


def model(which):
    repo = Path.home()/'.cache/huggingface/hub'/('models--'+MODELS[which])
    explicit = os.getenv('VF_MODEL_'+which.upper())
    base = Path(explicit).expanduser() if explicit else repo/'snapshots'/(repo/'refs/main').read_text().strip()
    for name in ('config.json','model.bin','tokenizer.json'):
        if not (base/name).is_file():
            raise FileNotFoundError(base/name)
    return base


def check():
    for tool in ('ffmpeg','ffprobe','node'):
        if not shutil.which(tool):
            raise RuntimeError('Missing ' + tool)
    for lib in ('av','PIL','numpy','yt_dlp','faster_whisper','sherpa_onnx','Vision','Foundation'):
        if not importlib.util.find_spec(lib):
            raise RuntimeError('Missing ' + lib)
    for name in MODELS:
        model(name)
    for name in ('voice','segmentation'):
        repo, rev, filename, digest = vf_sound.MODELS[name]
        p = Path(os.environ['VIDEO_FRAMES_CACHE'])/digest[:12]/filename
        if not p.is_file() or yt.sha256_of(p) != digest:
            raise RuntimeError(f'Missing or invalid speaker model: {name}')
    print('video-frames',VERSION,'| ffmpeg, ffprobe, Node, ASR ×2, diarization, Vision OK')


def fetch(folder, vid, url):
    # A failed download cannot be mistaken for a successful stream when resuming.
    with tempfile.TemporaryDirectory(dir=folder) as work:
        movie, meta, captions, sub = yt.fetch(url,Path(work),1080,[],0,True,precision=True)
        if meta['id'] != vid or meta['kind'] != 'youtube':
            raise ValueError('Unexpected video returned by source')
        media = 'source'+movie.suffix
        movie.rename(folder/media)
        track = None
        if captions:
            try:
                if yt.load_transcript(captions):
                    track = 'captions'+captions.suffix
                    captions.rename(folder/track)
            except (OSError,ValueError,yt.YtFramesError):
                print('Caption data unreadable. Continuing with original speech.')
        # No signed URLs, account state, or browser data in the result.
        meta['url'] = url
        meta.pop('description',None)
        save(folder/'source.json',dict(meta=meta,video=media,track=track,caption_info=sub if track else None))


def build(folder):
    source = read(folder/'source.json')
    movie = folder/source['video']
    sub = folder/source['track'] if source['track'] else None
    opts = yt.build_parser().parse_args([str(movie),'--preset','screen','--fps','1','--height','1080',
        '--no-dedup','--no-pointer','--no-board','--max-sheets','0','--grid','4x4',
        '--proxy-mb','256','--format','jpg','--max-zip-mb','0'])
    yt.validate(opts)
    opts.image_ext = 'jpg'
    opts.local_only = opts.original_audio = True
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        out=Path(temp)
        m = yt.make_bundle(movie,source['meta'],sub,source['caption_info'],out,opts)
        checks=vf_bundle.verify(out/'bundle',m)
        if checks['bad'] or checks['missing']:
            raise RuntimeError('Bundle integrity failure')
        if (folder/'bundle').exists():
            raise RuntimeError('Bundle already present. Use --fresh for a new run.')
        (out/'bundle').rename(folder/'bundle')


def language(m):
    import faster_whisper.tokenizer as tok
    code = (m['source'].get('language') or '').split('-')[0].lower()
    return code if code in tok._LANGUAGE_CODES else None


def child(script,*args):
    subprocess.run([sys.executable,'-I','-B','-u',str(HERE/script),*map(str,args)],check=True)


def transcribe(folder,m):
    b=folder/'bundle'
    # Seed only short technical tokens from this title and its publisher chapter headings.
    heads = [m['source'].get('title') or '']+[x['title'] for x in m['source']['chapters']]
    terms=list(dict.fromkeys(re.findall(r'[A-Za-z][A-Za-z0-9.+_-]{2,35}\b',' '.join(heads))))[:32]
    opts=['--model',model('large')]
    if terms:
        (folder/'terms.txt').write_text('\n'.join(terms)+'\n')
        opts.extend(['--terms',folder/'terms.txt'])
    lang=language(m)
    if lang:
        opts.extend(['--lang',lang])
    child('vf_bundle.py','transcribe',b,*opts)
    if not (b/'asr.json').exists():
        save(b/'asr.json',dict(lang=lang,model='large-v3-turbo',segments=[],reason='no speech detected'))


def validate_source(folder,vid):
    src=read(folder/'source.json')
    if src['meta']['id']!=vid:
        raise RuntimeError('Source ID mismatch. Use --fresh.')
    for name in [src['video']]+([src['track']] if src['track'] else []):
        if Path(name).name!=name or not (folder/name).is_file() or not (folder/name).stat().st_size:
            raise RuntimeError('Incomplete source. Use --fresh.')


def validate_bundle(folder,vid):
    b=folder/'bundle'
    m=read(b/'manifest.json')
    if m['source']['id']!=vid or m['tool']['version'] not in COMPATIBLE or not m['frames']:
        raise RuntimeError('Incompatible frame bundle. Use --fresh.')
    if any(x['file'] not in m['files'] for x in m['frames']):
        raise RuntimeError('Frame absent from manifest. Use --fresh.')
    verified=vf_bundle.verify(b,m)
    if verified['bad'] or verified['missing']:
        errors=verified['bad']+verified['missing']
        raise RuntimeError(f'Bundle integrity failure ({len(errors)} files, first {errors[0]}). Use --fresh.')


def run(folder, vid, url):
    state_file=folder/'status.json'
    state=read(state_file) if state_file.exists() else dict(version=VERSION,id=vid,stages={})
    if state.get('id')!=vid or state.get('version') not in COMPATIBLE:
        raise RuntimeError('Existing results belong to a different video/version. Use --fresh.')
    done=state['stages']
    order=('download','frames','asr','speakers','ocr','review')
    def step(name,action,outputs,validate=None):
        files=[folder/item for item in outputs]
        def valid():
            return all(p.is_file() and p.stat().st_size for p in files)
        if name in done and valid():
            if validate:
                state['stage']=name
                validate()
            print('[cached]', name)
            return
        if name in done and name in ('download','frames'):
            state['stage']=name
            raise RuntimeError('Missing cached source or manifest. Use --fresh.')
        for later in order[order.index(name):]:
            done.pop(later,None)
        state.update(status='running',stage=name)
        state.pop('error',None)
        save(state_file,state)
        print('[start]',name,flush=True)
        then=time.monotonic()
        action()
        if not valid():
            raise RuntimeError('Missing stage output: '+name)
        if name=='review':
            state['review_format']=REVIEW_FORMAT
        done[name]=round(time.monotonic()-then,2)
        print('[done]',name,done[name],'s',flush=True)
        save(state_file,state)

    try:
        step('download',lambda:fetch(folder,vid,url),['source.json'],lambda:validate_source(folder,vid))
        if 'frames' not in done and (folder/'bundle/manifest.json').exists():
            cached=read(folder/'bundle/manifest.json')
            if cached['source']['id']==vid and cached['tool']['version'] in COMPATIBLE:
                done['frames']=None
        step('frames',lambda:build(folder),['bundle/manifest.json'],lambda:validate_bundle(folder,vid))
        b=folder/'bundle'
        m=read(b/'manifest.json')
        if m['audio']['available']:
            step('asr',lambda:transcribe(folder,m),['bundle/asr.json'])
            def speakers():
                child('vf_sound.py','speakers',b,'--allow-empty')
                if read(b/'speakers.json')['turns'] and read(b/'asr.json')['segments']:
                    child('vf_sound.py','dialogue',b,'-o',folder/'dialogue.txt')
                else:
                    (folder/'dialogue.txt').write_text('No speaker-linked speech detected.\n')
            step('speakers',speakers,['bundle/speakers.json','dialogue.txt'])
        step('ocr',lambda:child('vf_screen.py',folder),['screen.jsonl','video_check.json'])
        if state.get('review_format')!=REVIEW_FORMAT or not vf_playback.cached(folder):
            done.pop('review',None)
        files=list(REVIEW_FILES)
        if m['audio']['available']:
            files.append('original.wav')
        if m['transcript'].get('available'):
            files.append('youtube.srt')
        step('review',lambda:child('vf_review.py',folder,model('small')),files)
        report=read(folder/'report.json')
        state.pop('error',None)
        state.update(status=report['status'],stage='finished',version=VERSION)
        save(state_file,state)
        print(json.dumps(report['summary'],ensure_ascii=False))
        print('Result:',folder/'review.html')
    except BaseException as exc:
        state.update(status='interrupted' if isinstance(exc,KeyboardInterrupt) else 'failed',
                     error=re.sub(r'https?://\S+','[URL]',str(exc))[:420])
        save(state_file,state)
        raise


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('url',nargs='?')
    parser.add_argument('--check',action='store_true')
    parser.add_argument('--fresh',action='store_true',help='Write a separate, new analysis.')
    parser.add_argument('--output-root',type=Path,default=Path('ytframes_out'))
    args=parser.parse_args()
    if args.check:
        check()
        return
    if not args.url:
        parser.error('YouTube URL required')
    vid,url=canonical(args.url)
    check()
    root=args.output_root.resolve()
    root.mkdir(parents=True,exist_ok=True)
    folder=Path(tempfile.mkdtemp(prefix=vid+'-',dir=root)) if args.fresh else root/vid
    if folder.is_symlink():
        raise ValueError('Cannot use symbolic link as output directory')
    folder.mkdir(mode=0o700,exist_ok=True)
    if not (folder/'status.json').exists() and any(p.name!='.lock' for p in folder.iterdir()):
        raise ValueError('Unrelated output exists. Use --fresh.')
    with (folder/'.lock').open('a') as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('Already running for this video. See '+str(folder/'status.json'))
        run(folder,vid,url)


if __name__=='__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError, yt.YtFramesError,subprocess.CalledProcessError) as exc:
        sys.exit('video-frames: '+str(exc))
