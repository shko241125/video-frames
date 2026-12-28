"""Render the limited Markdown used by local video-frames reports, without raw HTML."""
from html import escape
from pathlib import Path
import re

# User text, video titles, and transcripts must stay text. Do not read link targets.
INLINE = re.compile(r'\[([^\]\n]+)\]\(([^)\n]+)\)|\*\*([^*\n]+)\*\*|`([^`\n]+)`')
FRAME = re.compile(r'(?:bundle/)?frames/(?:f_)?([0-9]+)\.jpg')
DOC_LINKS = {'report.json','status.json','timeline.csv','speech.txt','dialogue.txt','speech.srt',
             'reviewed.srt','youtube.srt','differences.json','playback.mp4'}


def link(target, folder):
    if re.fullmatch(r'https://(?:youtu\.be/|www\.youtube\.com/watch\?v=)[\w-]{11}', target):
        return target
    if target.startswith('/'):
        path = Path(target)
        if path.parent != folder:
            return None
        target = path.name
    if target == 'review.html':
        return 'watch'
    if target in DOC_LINKS and (folder/target).is_file() and not (folder/target).is_symlink():
        return target
    frame = FRAME.fullmatch(target)
    if frame and len(frame[1]) <= 10:
        return 'watch#t=' + str(int(frame[1]))
    return None


def inline(text, folder):
    out = []
    start = 0
    for match in INLINE.finditer(text):
        out.append(escape(text[start:match.start()]))
        label, url, strong, code = match.groups()
        if label:
            dest = link(url, folder)
            label = escape(label)
            out.append(f'<a href="{escape(dest)}">{label}</a>' if dest else label)
        elif strong:
            out.append('<strong>'+escape(strong)+'</strong>')
        else:
            out.append('<code>'+escape(code)+'</code>')
        start = match.end()
    return ''.join(out)+escape(text[start:])


def markdown(text, folder):
    def fmt(value):
        return inline(value.strip(), folder)

    out = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if not line.strip():
            continue
        if line.startswith('~~~') or line.startswith('```'):
            block = []
            while i < len(lines) and not lines[i].startswith(line[:3]):
                block.append(lines[i])
                i += 1
            out.append('<pre><code>'+escape('\n'.join(block))+'</code></pre>')
            i += 1
        elif line.startswith('|'):
            group = [line]
            while i < len(lines) and lines[i].startswith('|'):
                group.append(lines[i])
                i += 1
            out.append('<div class="table-wrap"><table>')
            for n, row in enumerate(group):
                if re.fullmatch(r'[\s|:-]+', row):
                    continue
                tag = 'td' if n else 'th'
                cells = [f'<{tag}>{fmt(cell)}</{tag}>' for cell in row.strip('|').split('|')]
                out.append('<tr>'+''.join(cells)+'</tr>')
            out.append('</table></div>')
        elif line.startswith('- '):
            out.append('<ul><li>'+fmt(line[2:])+'</li>')
            while i < len(lines) and lines[i].startswith('- '):
                out.append('<li>'+fmt(lines[i][2:])+'</li>')
                i += 1
            out.append('</ul>')
        elif (head := re.match(r'^(#{1,3}) (.+)', line)):
            level = len(head[1])
            out.append(f'<h{level}>{fmt(head[2])}</h{level}>')
        else:
            out.append('<p>'+fmt(line)+'</p>')
    return '\n'.join(out)


BAR = """<style>
#vf-nav{display:flex;align-items:center;justify-content:center;flex-wrap:wrap;gap:4px;padding:9px 12px;
background:#112f34;color:#e2f6ef;font:600 14px/1.45 -apple-system,BlinkMacSystemFont,sans-serif}
#vf-nav a{color:inherit;text-decoration:none;padding:7px 12px;border-radius:6px}
#vf-nav a:hover{background:#235157}
#vf-nav a[aria-current]{background:#d6f5e9;color:#0a4942}
</style>"""
STYLE = """<style>
*{box-sizing:border-box}body{margin:0;background:#f3f6f4;color:#173339;
font:16px/1.72 -apple-system,BlinkMacSystemFont,"Apple SD Gothic Neo",sans-serif;word-break:keep-all;overflow-wrap:anywhere}
main{max-width:920px;margin:24px auto 60px;padding:clamp(18px,5vw,58px);background:white;border-radius:14px}
h1,h2,h3{line-height:1.35;letter-spacing:-.035em}h1{font-size:clamp(25px,4vw,36px);margin:0 0 10px}
h2{margin-top:40px;font-size:23px;border-top:1px solid #d3e0dd;padding-top:24px}
h3{font-size:19px;margin-top:26px}a{color:#006659;text-underline-offset:3px}li{margin-bottom:7px}
ul{padding-left:1.2em}.table-wrap{overflow:auto}table{width:100%;border-collapse:collapse;font-size:15px}
th,td{padding:10px 14px;text-align:left;border-bottom:1px solid #dae6e2;vertical-align:top}
th{background:#e7f2ee;color:#11594c;white-space:nowrap}tr:nth-child(even){background:#fafbfb}
pre{background:#eef4f2;padding:16px;border-radius:8px;white-space:pre-wrap;overflow-wrap:anywhere}code{font-size:.9em}
@media(max-width:740px){main{margin:0 auto}td,th{padding:8px}}
</style>"""
# Transfer only the playback position when following a sibling view. Navigation
# also works without JavaScript. Explicit timestamps on evidence links win.
POSITION = """<script>
document.addEventListener('click',function(event){
 const link=event.target.closest('a');
 if(!link||!['watch','report','validation'].includes((link.getAttribute('href')||'').split('#')[0]))return;
 if(!link.closest('#vf-nav')&&link.hash)return;
 const movie=document.getElementById('movie');
 const stamp=movie?.readyState?movie.currentTime:Number(new URLSearchParams(location.hash.slice(1)).get('t'));
 link.hash=Number.isFinite(stamp)&&stamp>0?'t='+stamp.toFixed(3):'';
});
</script>"""


def views(page, validation=None):
    """Return same-tab HTML endpoints for one explicitly selected player."""
    compare = page.name == 'compare.html'
    titles = {'watch': '원음 비교' if compare else '영상 분석'}
    texts = {}
    summary = page.parent/'comparison.md'
    if not compare and summary.is_file() and not summary.is_symlink():
        titles['report'] = '분석 보고서'
        texts['report'] = summary.read_text(encoding='utf-8')
    if validation is not None:
        titles['validation'] = '상세 검증 보고서'
        texts['validation'] = validation

    def nav(key):
        links = []
        for route, title in titles.items():
            attr = ' aria-current="page"' if route == key else ''
            links.append(f'<a href="{route}"{attr}>{title}</a>')
        return '<nav id="vf-nav" aria-label="자료 전환">'+''.join(links)+'</nav>'+POSITION

    html = page.read_text(encoding='utf-8')
    html = html.replace(' target="_blank"', '').replace('</head>', BAR+'</head>', 1)
    if 'report' in texts:
        html = html.replace('href="comparison.md"', 'href="report"')
    result = {'watch': html.replace('<body>', '<body>'+nav('watch'), 1).encode('utf-8')}
    for key, text in texts.items():
        body = markdown(text, page.parent)
        result[key] = (f'<!doctype html><html lang="ko"><head><meta charset="utf-8">'
                       f'<meta name="viewport" content="width=device-width,initial-scale=1">'
                       f'<title>{titles[key]} · video-frames</title>{BAR}{STYLE}</head><body>'
                       f'{nav(key)}<main>{body}</main></body></html>').encode('utf-8')
    return result
