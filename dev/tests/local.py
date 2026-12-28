"""Offline checks for a Mac runtime. Uses no web requests or user files."""
import json, os, subprocess, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
root = Path(os.environ.get('VF_TEST_SKILL',Path(__file__).resolve().parents[2]/'skills/video-frames')).resolve()
sys.path.insert(0,str(root/'scripts'))
import vf_local as vf
import vf_compare as compare
import vf_review as review
import vf_playback as playback
import vf_preview as preview
import vf_screen as screen
from ytframes import comparison_track, _friendly_download_error

VID='aBcdeFGH_9-'
URL='https://www.youtube.com/watch?v='+VID


class InputTests(unittest.TestCase):
    def test_links(self):
        for link in [URL,URL+'&t=55&list=test','https://youtu.be/'+VID+'?si=x',
            'm.youtube.com/shorts/'+VID,'https://youtube.com/live/'+VID+'?feature=share',
            'https://www.youtube-nocookie.com/embed/'+VID]:
            self.assertEqual(vf.canonical(link),(VID,URL))

    def test_bad_links(self):
        for bad in ['file:///film.mkv','https://youtube.com/playlist?list=X','https://youtu.be/12345',
                    URL+'&v=abcdefghij1',URL.replace('.com','.com.invalid'),URL.replace('https','ftp'),
                    'https://youtu.be@elsewhere.net/'+VID]:
            with self.assertRaises(ValueError):vf.canonical(bad)

    def test_caption_preference(self):
        own=[{'url':'https://example.invalid/asr'}]
        translated=[{'url':'https://example.invalid/asr?tlang=ko'}]
        base=dict(language='ko-KR',subtitles={'en':own,'ko':own},
                  automatic_captions={'en-orig':own,'ko-orig':own,'ko':translated})
        self.assertEqual(comparison_track(base),('ko-orig','auto'))
        base['automatic_captions'].pop('ko-orig')
        self.assertEqual(comparison_track(base),('ko','manual'))
        base['subtitles'].pop('ko')
        self.assertIsNone(comparison_track(base))

    def test_unknown_language(self):
        own=[{'url':'https://example.invalid/asr'}]
        self.assertIsNone(comparison_track(dict(subtitles={'ko':own,'en':own})))
        self.assertIsNone(comparison_track(dict(automatic_captions={'ko-orig':own,'en-orig':own})))
        self.assertIsNone(vf.language(dict(source={},transcript={'lang':'en','kind':'manual'})))
        self.assertEqual(vf.language(dict(source={'language':'ko-KR'})),'ko')
        self.assertNotIn('pip',_friendly_download_error(Exception('HTTP Error 403: Forbidden')))

    def test_subtitle_evidence(self):
        left=[[0,'이'],[1,'21'],[2,'이동평균선']]
        right=[[0,'이'],[1,'20일'],[2,'이동평균선']]
        frames=[dict(t=i,screen='20일 이동평균선') for i in range(4)]
        diff=compare.differences(left,right,frames)
        self.assertEqual(len(diff),1)
        self.assertTrue(diff[0]['candidate'] and diff[0]['numeric'])
        self.assertEqual(diff[0]['evidence'],[0,1,2,3])
        self.assertFalse(compare.differences(left,left,frames))
        for line in ['120일 이동평균선','-20일 이동평균선','1.20일 이동평균선','']:
            for r in frames:r['screen']=line
            self.assertFalse(compare.differences(left,right,frames)[0]['candidate'])

    def test_numbers(self):
        for x,y in [('1.5','15'),('5','-5'),('1.2','1.3'),('1.5','+1.5'),('15','1.5')]:
            frames=[dict(t=0,screen=y)]
            diff=compare.differences([[0,x]],[[0,y]],frames)
            self.assertTrue(diff[0]['numeric'])
            self.assertEqual((diff[0]['asr'],diff[0]['caption']),(x,y))
            self.assertTrue(compare.review_ranges([[0,x]],diff,frames,5))
        self.assertEqual(compare.clean('−５.５%'),'-5.5%')

    def test_time_and_confidence(self):
        frames=[dict(t=t,screen='no evidence') for t in range(50)]
        self.assertFalse(compare.differences([[0,'ten']],[[5,'eleven']],frames))
        r=compare.review_ranges([[0,'test',.3],[1,'ok',.91],[49,'end',.2]],[],frames,49.5)
        self.assertEqual((r[0]['start'],r[-1]['end']),(0,49.5))
        self.assertFalse(compare.review_ranges([],[],frames,50))
        compare.compare_windows([],[],frames)
        self.assertIsNone(frames[0]['screen_asr'])

    def test_speaker_transition(self):
        seq=[dict(text='네 이제',t=1,d=3,w=[[1,'네',.9],[3,'이제',.85]])]
        self.assertEqual(review.speaker_boundaries(seq,['A','A']),[])
        events=review.speaker_boundaries(seq,['A','B'])
        self.assertEqual(len(events),1)
        windows=compare.review_ranges(seq[0]['w'],[],[],5,events)
        self.assertIn([1,'speaker-boundary'],windows[0]['flags'])

    def test_escaping(self):
        self.assertTrue(review.cell(' =1+1').startswith("'"))
        with tempfile.TemporaryDirectory() as tmp:
            review.render(Path(tmp),{'title':'</script><script>test</script>'},{},[],[],[],[],[])
            h=(Path(tmp)/'review.html').read_text()
            self.assertNotIn('<script>test</script>',h)
            self.assertNotIn('TOP 18',h)

    def test_separate_subtitles(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'youtube.srt'
            subs=[dict(t=0,d=3,text='one'),dict(t=0,d=1,text='two'),dict(t=1,d=2,text='three')]
            self.assertEqual(review.export_captions(path,subs,2),2)
            text=path.read_text(encoding='utf-8-sig')
            self.assertIn('00:00:00,000 --> 00:00:01,000\none two',text)
            self.assertIn('00:00:01,000 --> 00:00:02,000\nthree',text)

    def test_digital_silence(self):
        import numpy as np
        from vf_bundle import wordless
        quiet=np.zeros(12*16000,dtype=np.float32)
        self.assertEqual(wordless([],quiet),[])
        self.assertEqual(wordless([],quiet[:4800]),[])
        sparse=quiet.copy()
        sparse[5000:5100]=0.1
        self.assertEqual(wordless([],sparse),[])
        self.assertTrue(wordless([],np.full_like(quiet,0.1)))

    def test_video_conversion(self):
        with tempfile.TemporaryDirectory() as tmp:
            f=Path(tmp)
            subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','color=cyan:s=160x90:d=2:r=25',
                            '-f','lavfi','-i','anullsrc=r=48000:cl=stereo','-t','2','-c:v','mpeg4',
                            '-c:a','pcm_s16le',str(f/'source.mkv')],check=True)
            vf.save(f/'source.json',dict(video='source.mkv'))
            meta=playback.prepare(f)
            self.assertEqual((meta['video'],meta['frames'],meta['fps'],meta['audio']),('libx264',50,25,'aac'))
            self.assertTrue(playback.cached(f))
            (f/'playback.mp4').write_bytes(b'broken')
            self.assertFalse(playback.cached(f))
            self.assertEqual(playback.prepare(f)['frames'],50)

    def test_local_preview(self):
        import threading
        from http.client import HTTPConnection
        with tempfile.TemporaryDirectory() as temp:
            f=Path(temp)
            page=f/'review.html'
            page.write_text('review')
            (f/'playback.mp4').write_bytes(b'0123456789')
            (f/'source.json').write_text('private')
            (f/'speech.txt').symlink_to(f/'source.json')
            with preview.server([page]) as server:
                thread=threading.Thread(target=server.serve_forever,daemon=True)
                thread.start()
                prefix=next(iter(server.pages))
                def get(file,headers=None,method='GET'):
                    con=HTTPConnection(*server.server_address,timeout=3)
                    con.request(method,prefix+file,headers=headers or {})
                    res=con.getresponse()
                    result=(res.status,res.read(),res.getheader('Content-Range'))
                    con.close()
                    return result
                try:
                    self.assertEqual(get('review.html'),(200,b'review',None))
                    self.assertEqual(get('watch'),(200,b'review',None))
                    self.assertEqual(get('validation')[0],404)
                    self.assertEqual(get('report')[0],404)
                    self.assertEqual(get('playback.mp4',method='HEAD'),(200,b'',None))
                    for r,content,span in [('2-5',b'2345','2-5'),('8-',b'89','8-9'),('-1',b'9','9-9')]:
                        self.assertEqual(get('playback.mp4',{'Range':'bytes='+r}),(206,content,'bytes '+span+'/10'))
                    self.assertEqual(get('playback.mp4',{'Range':'bytes=11-'})[0],416)
                    for name in ('source.json','../review.html','speech.txt','compare.html',''):
                        self.assertEqual(get(name)[0],404)
                    self.assertEqual(get('review.html',{'Host':'example.invalid'})[0],404)
                finally:
                    server.shutdown()
                    thread.join()

    def test_inline_reports(self):
        import io
        from contextlib import redirect_stdout
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp).resolve()
            review = f/'review.html'
            review.write_text('<head></head><body><a target="_blank" href="comparison.md">open</a></body>')
            (f/'comparison.md').write_text('# Result\n\n[00:01](bundle/frames/f_000001.jpg)')
            report = f/'validation.md'
            report.write_text(f'# Check\n\n| A | B |\n|---|---|\n| 1 | 2 |\n\n[Go]({review})\n'
                              '[Bad](javascript:alert) [Other](/unrelated/review.html)\n<script>bad()</script>')
            with preview.server([review], validation=report) as httpd:
                prefix = next(iter(httpd.pages))
                entries = httpd.views
                self.assertEqual(set(entries), {prefix+k for k in ('watch','report','validation')})
                self.assertIn(b'href="report"', entries[prefix+'watch'])
                self.assertNotIn(b'_blank', entries[prefix+'watch'])
                self.assertIn(b'href="watch#t=1"', entries[prefix+'report'])
                page = entries[prefix+'validation'].decode()
                self.assertIn('<table>', page)
                self.assertIn('href="watch">Go', page)
                self.assertIn('&lt;script&gt;', page)
                for token in ('javascript:', '/unrelated', '<script>bad()', str(f)):
                    self.assertNotIn(token, page)
            with preview.server([review]) as httpd:
                self.assertFalse(any(k.endswith('validation') for k in httpd.views))
            with patch.object(Path, 'home', return_value=f):
                logs = []
                for _ in range(2):
                    with redirect_stdout(io.StringIO()) as lines:
                        preview.reusable([review], report, 0)
                        logs.append(lines.getvalue())
                self.assertEqual(logs[0], logs[1])
                self.assertIn('/0/validation', logs[0])

    def test_silent_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            f=Path(tmp)
            src=dict(id=VID,kind='youtube',url=URL,title='Silent sample',duration=2.2,
                     language=None,chapters=[],upload_date=None,channel=None)
            subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','color=navy:s=480x270:d=2.2:r=10',
                            '-c:v','libx264',str(f/'source.mp4')],check=True)
            vf.save(f/'source.json',dict(meta=src,video='source.mp4',track=None,caption_info=None))
            vf.save(f/'status.json',dict(id=VID,version=vf.VERSION,stages=dict(download=0)))
            def local_child(name,*args):
                if name=='vf_screen.py':
                    with patch.object(screen,'recognize',return_value=[]):screen.inspect(*args)
                elif name=='vf_review.py':review.reports(*args)
                else:self.fail(name)
            with patch.object(vf,'child',side_effect=local_child) as child, patch.object(vf,'fetch',side_effect=AssertionError):
                vf.run(f,VID,URL)
                report=vf.read(f/'report.json')
                self.assertEqual(report['status'],'partial')
                self.assertEqual(report['summary']['frames'],3)
                self.assertEqual(report['summary']['captions'],0)
                self.assertEqual(report['summary']['speech_status'],'no_audio_track')
                self.assertFalse(report['summary']['comparison_available'])
                media=vf.read(f/'playback.json')
                self.assertEqual((media['frames'],media['fps'],media['video'],media['audio']),(22,10,'copy',None))
                self.assertTrue((f/'playback.mp4').stat().st_size)
                self.assertIn('<video ',(f/'review.html').read_text())
                self.assertNotIn('0개 차이', (f/'comparison.md').read_text())
                self.assertFalse((f/'youtube.srt').exists())
                child.reset_mock()
                vf.run(f,VID,URL)
                child.assert_not_called()
                (f/'playback.mp4').unlink()
                vf.run(f,VID,URL)
                self.assertTrue(playback.cached(f))
                self.assertEqual(child.call_count,1)
                child.reset_mock()
                (f/'speech.srt').unlink()
                vf.run(f,VID,URL)
                self.assertTrue((f/'speech.srt').exists())
                self.assertEqual(child.call_count,1)
                next((f/'bundle/frames').glob('*.jpg')).unlink()
                with self.assertRaisesRegex(RuntimeError,'integrity'):vf.run(f,VID,URL)
                self.assertEqual(vf.read(f/'status.json')['status'],'failed')

if __name__=='__main__':unittest.main(verbosity=2)
