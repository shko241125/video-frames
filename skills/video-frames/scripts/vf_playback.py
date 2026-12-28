"""Generate a browser MP4 from the source, independent of the 1 fps review frames."""
import base64
import io
import json
from pathlib import Path
import subprocess
import tempfile

from PIL import Image

ASSETS = Path(__file__).resolve().parent.parent / 'assets'


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def streams(path):
    data = subprocess.check_output([
        'ffprobe', '-v', 'error', '-of', 'json', '-show_entries',
        'stream=codec_type,codec_name,pix_fmt,width,height,avg_frame_rate,duration,nb_frames',
        str(path)])
    tracks = json.loads(data)['streams']
    video = next(t for t in tracks if t['codec_type'] == 'video')
    audio = next((t for t in tracks if t['codec_type'] == 'audio'), None)
    return video, audio


def source_file(folder):
    name = read(folder/'source.json')['video']
    if Path(name).name != name or (folder/name).is_symlink():
        raise ValueError('Unexpected source path')
    return folder/name


def fingerprint(source):
    stat = source.stat()
    return [source.name, stat.st_size, stat.st_mtime_ns]


def cached(folder):
    try:
        if (folder/'playback.mp4').is_symlink() or (folder/'playback.json').is_symlink():
            return False
        info = read(folder/'playback.json')
        stat = (folder/'playback.mp4').stat()
        return (info['source'] == fingerprint(source_file(folder))
                and info['bytes'] == stat.st_size and info['mtime'] == stat.st_mtime_ns)
    except (OSError, KeyError, TypeError, ValueError):
        return False


def prepare(folder):
    if cached(folder):
        return read(folder/'playback.json')
    src = source_file(folder)
    original = fingerprint(src)
    video, audio = streams(src)
    copy = video['codec_name'] == 'h264' and video.get('pix_fmt') in ('yuv420p', 'yuvj420p')
    cmd = ['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-i', str(src),
           '-map', '0:v:0', '-map_metadata', '-1', '-map_chapters', '-1']
    if copy:
        cmd += ['-c:v', 'copy']
    else:
        cmd += ['-vf', 'pad=ceil(iw/2)*2:ceil(ih/2)*2', '-c:v', 'libx264',
                '-crf', '18', '-preset', 'veryfast', '-pix_fmt', 'yuv420p',
                '-fps_mode', 'passthrough']
    if audio:
        cmd += ['-map', '0:a:0', '-c:a', 'aac', '-b:a', '160k']
    else:
        cmd += ['-an']
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        out = Path(temp)/'playback.mp4'
        subprocess.run(cmd + ['-movflags', '+faststart', str(out)], check=True)
        v, a = streams(out)
        if (v['codec_name'] != 'h264' or bool(a) != bool(audio)
                or (a and a['codec_name'] != 'aac') or fingerprint(src) != original):
            raise RuntimeError('Invalid playback tracks or source changed')
        count, duration = int(v['nb_frames']), float(v['duration'])
        if count <= 0 or duration <= 0:
            raise RuntimeError('Empty playback video')
        check = folder/'video_check.json'
        if check.exists():
            film = read(check)
            if abs(duration - float(film['video_end'])) > max(.25, 2*duration/count):
                raise RuntimeError('Playback duration differs from source')
        info = dict(source=original, bytes=out.stat().st_size, mtime=out.stat().st_mtime_ns,
                    video='copy' if copy else 'libx264', audio='aac' if a else None,
                    frames=count, duration=duration, fps=round(count/duration, 3),
                    width=v['width'], height=v['height'])
        meta = Path(temp)/'playback.json'
        meta.write_text(json.dumps(info, indent=2), encoding='utf-8')
        out.replace(folder/out.name)
        meta.replace(folder/meta.name)
    return info


def thumbnail(path, width=240):
    with Image.open(path) as image:
        image.thumbnail((width, width))
        buffer = io.BytesIO()
        image.convert('RGB').save(buffer, 'JPEG', quality=78)
        return 'data:image/jpeg;base64,' + base64.b64encode(buffer.getvalue()).decode('ascii')


def timeline(folder, captions, duration):
    """Cue boundaries match youtube.srt. Keep overlapping speaker turns intact."""
    turns = folder/'bundle/speakers.json'
    words = read(folder/'words.json')
    return dict(words=sorted([[w['start'], w['estimated_end'], w['word']] for w in words]),
                turns=read(turns)['turns'] if turns.exists() else [],
                cues=[[t/1000, u/1000, text] for t, u, text in captions if t < duration*1000])


def publish(path, template, data, poster='', media='playback.mp4'):
    # Source fingerprint and cache timestamps stay in the local metadata file.
    if 'media' in data:
        data = dict(data, media={k: v for k, v in data['media'].items() if k not in ('source', 'mtime')})
    payload = json.dumps(data, ensure_ascii=False, allow_nan=False,
                         separators=(',', ':')).replace('<', '\\u003c')
    html = (template.replace('__PLAYER__', (ASSETS/'player.html').read_text())
            .replace('__SYNC__', (ASSETS/'sync.js').read_text())
            .replace('__MEDIA__', media).replace('__POSTER__', poster)
            .replace('__DATA__', payload))
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        staged = Path(temp)/path.name
        staged.write_text(html, encoding='utf-8')
        staged.replace(path)
