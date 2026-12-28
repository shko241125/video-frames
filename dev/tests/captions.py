"""Which caption track is taken when a video has several: dubs, translations, uploader's subtitles."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/../../skills/video-frames/scripts")
from ytframes import choose_subtitle as pick
own = lambda l: [{"url": f"https://x/t?kind=asr&lang={l}"}]
to = lambda a, b: [{"url": f"https://x/t?kind=asr&lang={a}&tlang={b}"}]
dubbed = {"en-orig": own("en"), "id-orig": own("id"), "ja-orig": own("ja"), "ko-orig": own("ko"), "en": own("en"), "ko": to("en", "ko")}
bad = 0
for name, info, want in [
    ("dubbed, spoken in Korean", {"language": "ko", "automatic_captions": dubbed}, ("ko-orig", "auto")),
    ("dubbed, spoken in Japanese", {"language": "ja", "automatic_captions": dubbed}, ("ja-orig", "auto")),
    ("dubbed, regional code", {"language": "en-US", "automatic_captions": dubbed}, ("en-orig", "auto")),
    ("dubbed, video's track missing", {"language": "fr", "automatic_captions": dubbed}, None),
    ("dubbed, only a translation into the video's", {"language": "ko", "automatic_captions": {k: v for k, v in dubbed.items() if k != "ko-orig"}}, None),
    ("one track", {"language": "ko", "automatic_captions": {"ko-orig": own("ko"), "ko": own("ko"), "en": to("ko", "en")}}, ("ko-orig", "auto")),
    ("one track, language wrongly given", {"language": "en", "automatic_captions": {"ko-orig": own("ko"), "en": to("ko", "en")}}, ("ko-orig", "auto")),
    ("language unknown", {"automatic_captions": {"ko-orig": own("ko"), "en": to("ko", "en")}}, ("ko-orig", "auto")),
    ("no -orig track", {"language": "ko", "automatic_captions": {"en": to("ko", "en"), "ko": own("ko")}}, ("ko", "auto")),
    ("only translations", {"automatic_captions": {"en": to("ko", "en")}}, None),
    ("uploader's subtitles win", {"language": "ko", "subtitles": {"ko": own("ko")}, "automatic_captions": dubbed}, ("ko", "manual")),
]:
    got = pick(info, ["ko", "en"])
    bad += got != want
    print("ok " if got == want else "BAD", name, got)
sys.exit(bad > 0)
