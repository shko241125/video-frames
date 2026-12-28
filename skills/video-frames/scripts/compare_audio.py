"""Measure audio's contribution on paired 1fps analyses. No network or file upload.

Use the runtime Python and point to the completed run and its muted control.
--make-muted creates a new control from the original stored video; never edits the input.
"""
from __future__ import annotations

import argparse
from contextlib import redirect_stdout
from collections import Counter
import json
from pathlib import Path
import subprocess
import sys
import shutil
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import vf_local as vf
import vf_screen
import vf_review
import av


def check(ok, message):
    if not ok:
        raise ValueError(message)


def make_muted(src, control):
    """Remove sound without re-encoding pictures. Keep the same sidecar captions."""
    info = vf.read(src/'source.json')
    names = [n for n in [info['video'], info['track']] if n]
    check(all(Path(n).name == n and (src/n).is_file() for n in names), 'Missing or invalid media paths')
    control.mkdir(mode=0o700, parents=True, exist_ok=False)
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-n', '-i', str(src/info['video']),
                    '-map', '0:v:0', '-map_chapters', '-1', '-map_metadata', '-1',
                    '-an', '-c:v', 'copy', str(control/'source.mkv')], check=True)
    info['video'] = 'source.mkv'
    if info['track']:
        shutil.copyfile(src/info['track'], control/info['track'])
    vf.save(control/'source.json', info)
    timings = {}
    for stage, action in [('frames', vf.build), ('ocr', vf_screen.inspect),
                          ('review', lambda path: vf_review.reports(path, None))]:
        start = time.monotonic()
        action(control)
        timings[stage] = round(time.monotonic()-start, 2)
        vf.save(control/'timings.json', timings)


def lines(path):
    with path.open(encoding='utf-8') as f:
        return [json.loads(line) for line in f]


def compare(src, control):
    full = vf.read(src/'report.json')
    muted = vf.read(control/'report.json')
    check(full['source']['id'] == muted['source']['id'], 'Different source IDs')
    check(full['summary']['words'] and not muted['summary']['words'], 'Expected speech only in full analysis')
    for folder, expected in [(src, True), (control, False)]:
        info = vf.read(folder/'source.json')
        check(Path(info['video']).name == info['video'], 'Invalid media name')
        with av.open(str(folder/info['video'])) as video:
            check(bool(video.streams.audio) == expected and len(video.streams.video)>0, 'Unexpected media tracks')
        manifest = vf.read(folder/'bundle/manifest.json')
        check(manifest['sampling']['fps'] == 1, 'Expected 1fps sampling')
        checked = vf.vf_bundle.verify(folder/'bundle', manifest)
        check(not checked['missing'] and not checked['bad'], 'Bundle verification failed')
        check(not any(folder == control and (folder/n).exists() for n in
                      ['bundle/asr.json', 'bundle/speakers.json', 'original.wav']), 'Control contains speech artifacts')
        film = vf.read(folder/'video_check.json')
        check(not (film['missing'] or film['extra'] or film['source_gaps'] or film['truncated']),
              'Incomplete video coverage')
    def caps(folder):
        p = folder/'bundle/transcript.json'
        return vf.read(p) if p.exists() else []
    check(caps(src) == caps(control), 'Caption tracks differ')
    a = lines(src/'timeline.jsonl')
    b = lines(control/'timeline.jsonl')
    x = lines(src/'screen.jsonl')
    y = lines(control/'screen.jsonl')
    check(len(a) == len(b) == len(x) == len(y) == full['video']['expected'] and a, 'Different lengths')
    for i,(f,g,r,s) in enumerate(zip(a,b,x,y)):
        check(f['t'] == g['t'] == r['t'] == s['t'] == i and r['sha256'] == s['sha256'],
              f'Frame mismatch at {i}')
        check(f['screen'] == g['screen'] == r['screen'] == s['screen'] and f['yt'] == g['yt']
              and f['screen_yt'] == g['screen_yt'], f'OCR or captions differ at {i}')
        check(not g['asr'] and not g['voice'] and g['screen_asr'] is None and g['dbfs'] is None,
              f'Unexpected audio evidence at {i}')
    scores = [(r['screen_yt'],r['screen_asr']) for r in a
              if r['screen_yt'] is not None and r['screen_asr'] is not None]
    thresholds = {}
    for cutoff in (.8,.9,1.0):
        thresholds[str(cutoff)] = dict(
            captions=sum(u >= cutoff for u,v in scores), speech=sum(v >= cutoff for u,v in scores),
            both=sum(min(u,v) >= cutoff for u,v in scores), either=sum(max(u,v) >= cutoff for u,v in scores))
    diffs = vf.read(src/'differences.json')
    ranges = sorted((q['start'],q['end']) for q in vf.read(src/'recheck.json'))
    covered = 0
    right = 0
    for t,u in ranges:
        covered += max(0, u-max(t,right))
        right = max(right,u)
    return dict(frames=len(a), caption_segments=len(caps(src)), screen_text=sum(bool(r['screen']) for r in a),
                comparable_frames=len(scores), screen_agreement=thresholds,
                higher=dict(captions=sum(u>v for u,v in scores),speech=sum(v>u for u,v in scores),
                            equal=sum(v==u for u,v in scores)),
                asr_only_ticks=sum(bool(r['asr']) and not r['yt'] for r in a),
                captions_only_ticks=sum(bool(r['yt']) and not r['asr'] for r in a),
                no_ocr_with_words=sum(not r['screen'] and bool(r['asr']) for r in a),
                differences=len(diffs), screen_support=Counter(e['screen_support'] for e in diffs),
                reason=Counter(e['reason'] for e in diffs), candidates=sum(e['candidate'] for e in diffs),
                recheck_windows=len(ranges), recheck_union_seconds=round(covered,3),
                vad_seconds=round(sum(r['vad_sec'] for r in a),3),
                full=full['summary'], muted=muted['summary'],
                metric='Ordered normalized OCR characters matched in [t-4,t+5). Not a speech accuracy metric.')


def render_comparison(folder, stats, template=None, output=None, examples=None, initial=0, frame_root=''):
    """Use the same source clock and timed tracks as the review page."""
    from html import escape
    import vf_playback as playback
    rows = lines(folder/'timeline.jsonl')
    media = playback.prepare(folder)
    subfile = folder/'bundle/transcript.json'
    duration = vf.read(folder/'video_check.json')['video_end']
    cues = vf_review.caption_cues(vf.read(subfile), duration) if subfile.is_file() else []
    if examples is None:
        examples = [[item['evidence'][0], item['caption'],
                     '교정 후보 · 전사 ‘'+item['asr']+'’ / 자막 ‘'+item['caption']+'’']
                    for item in vf.read(folder/'candidates.json')[:12]]
    if template is None:
        template = (playback.ASSETS/'compare.html').read_text()
        full = stats['full']
        summary = (f"동일한 화면 {stats['frames']:,}장 · OCR 후보 {stats['screen_text']:,}장 · "
                   f"YouTube 자막 {stats['caption_segments']:,}구간 · 원음 전사 {full['words']:,}단어 · "
                   f"화자 {full['speakers']}명 추정 · 재전사 {stats['recheck_windows']}구간. ")
        if stats['caption_segments']:
            summary += f"원음과 자막의 차이 {stats['differences']}건 중 교정 후보는 {stats['candidates']}건입니다."
        title = vf.read(folder/'report.json')['source'].get('title') or '원음 유무 비교'
        template = template.replace('__TITLE__', escape(title).replace('_', '&#95;')).replace('__SUMMARY__', summary)
    data = dict(rows=rows, checks=vf.read(folder/'recheck.json'), proof=examples, media=media,
                initial=initial, frameRoot=frame_root, tracks=playback.timeline(folder, cues, duration))
    template = template.replace('__COMPARE__', (playback.ASSETS/'compare.js').read_text())
    playback.publish(output or folder/'compare.html', template, data,
                     playback.thumbnail(folder/rows[initial]['frame'], 720))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('full', type=Path)
    parser.add_argument('muted', type=Path)
    parser.add_argument('--make-muted', action='store_true', help='Requires ffmpeg and macOS Vision')
    parser.add_argument('--html', action='store_true', help='Write compare.html in the full run')
    args = parser.parse_args()
    if args.make_muted:
        check(vf.read(args.full/'report.json')['summary']['words'], 'Full run must have a transcript')
        with redirect_stdout(sys.stderr):
            make_muted(args.full.resolve(),args.muted.resolve())
    stats = compare(args.full, args.muted)
    if args.html:
        render_comparison(args.full, stats)
    print(json.dumps(stats, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
