from __future__ import annotations
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import ACTIVE, QueueManager, Store, command_for, extract_behance_media, human_error, normalize_url, parse_links, platform_of, validate_options


class FakeEngine:
    def ready(self): return True
    def status(self): return {'ready':True,'busy':False,'error':'','message':'Fixture tools','components':{}}
    def command(self): return [sys.executable, str(Path(__file__).with_name('fake_engine.py'))]
    def ffmpeg(self): return shutil.which('ffmpeg') or '/usr/bin/ffmpeg'
    def ffprobe(self): return shutil.which('ffprobe') or '/usr/bin/ffprobe'
    def deno(self): return None


def wait_for(predicate, timeout=10):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        value=predicate()
        if value:return value
        time.sleep(.04)
    raise AssertionError('Timed out waiting for task state')


class LinkTests(unittest.TestCase):
    def test_instagram_video_links_and_batch_processing(self):
        from yt_dlp.extractor.instagram import InstagramIE
        urls = [
            'https://www.instagram.com/reel/CxTest12345/?igsh=share123',
            'https://instagram.com/p/CxTest54321/?utm_source=copy_link',
            'https://m.instagram.com/tv/CxTest98765/?feature=share',
        ]
        links, errors = parse_links('\n'.join(urls + [urls[0]]))
        self.assertFalse(errors)
        self.assertEqual(len(links), 3)
        self.assertEqual([platform_of(url) for url in links], ['Instagram'] * 3)
        for link in links:
            self.assertTrue(InstagramIE.suitable(link), link)
        self.assertIn('igsh=share123', links[0])
        self.assertIn('utm_source=copy_link', links[1])
        self.assertTrue(links[2].startswith('https://www.instagram.com/tv/'))
        for url in ['https://instagram.com.evil.test/reel/123', 'https://user:pass@instagram.com/reel/123']:
            with self.subTest(url=url), self.assertRaises(ValueError):
                normalize_url(url)

    def test_instagram_passes_cookies_and_proxy_to_downloader(self):
        with tempfile.TemporaryDirectory() as folder:
            cookie = Path(folder) / 'cookies.txt'
            cookie.write_text('# Netscape HTTP Cookie File\n')
            options = validate_options({'folder': folder, 'proxy': 'http://127.0.0.1:7890', 'cookies': str(cookie)})
            url = normalize_url('https://www.instagram.com/reel/CxTest12345/?igsh=xyz')
            argv = command_for(FakeEngine(), url, options, 'Instagram')
            self.assertEqual(argv[argv.index('--proxy') + 1], options['proxy'])
            self.assertEqual(argv[argv.index('--cookies') + 1], str(cookie))
            self.assertEqual(argv[-2:], ['--', url])
            self.assertIn('Instagram', argv[argv.index('--output') + 1])

    def test_facebook_and_bilibili_video_links_and_extractors(self):
        from yt_dlp.extractor.facebook import FacebookIE, FacebookReelIE
        from yt_dlp.extractor.bilibili import BiliBiliIE
        cases = {
            'https://www.facebook.com/watch/?v=123456&ref=share': ('Facebook', FacebookIE),
            'https://www.facebook.com/reel/123456/': ('Facebook', FacebookReelIE),
            'https://www.bilibili.com/video/BV1xx411c7mD?p=3&share_source=copy_web': ('哔哩哔哩', BiliBiliIE),
            'https://m.bilibili.com/video/BV1xx411c7mD?p=2': ('哔哩哔哩', BiliBiliIE),
        }
        for url,(platform,extractor) in cases.items():
            with self.subTest(url=url):
                normalized = normalize_url(url)
                self.assertEqual(platform_of(normalized), platform)
                self.assertTrue(extractor.suitable(normalized))
                if '?p=' in url: self.assertIn('?p=', normalized)
        for url in ['https://fb.watch/abc123/', 'https://www.facebook.com/share/r/abc123/', 'https://b23.tv/abc123']:
            with self.subTest(url=url):
                self.assertEqual(normalize_url(url),url)
        self.assertIn('ref=share',normalize_url('https://www.facebook.com/watch/?v=123456&ref=share'))

    def test_mixed_batch_and_reject_new_platform_lookalikes(self):
        links,errors=parse_links('https://fb.watch/abc\nhttps://www.bilibili.com/video/BV1xx411c7mD?p=3\nhttps://vimeo.com/123')
        self.assertFalse(errors)
        self.assertEqual([platform_of(url) for url in links], ['Facebook','哔哩哔哩','Vimeo'])
        for url in ['https://facebook.com.evil.test/reel/1','https://b23.tv.evil.test/abc','https://bilibili.com.evil.test/video/BV1xx411c7mD','https://u:p@facebook.com/reel/1']:
            with self.subTest(url=url),self.assertRaises(ValueError): normalize_url(url)

    def test_facebook_and_bilibili_preserve_proxy_cookies_and_playlist_setting(self):
        with tempfile.TemporaryDirectory() as folder:
            cookie=Path(folder)/'cookies.txt';cookie.write_text('# Netscape HTTP Cookie File\n')
            options=validate_options({'folder':folder,'proxy':'http://127.0.0.1:7890','cookies':str(cookie)})
            for platform,url in [('Facebook','https://www.facebook.com/reel/123456'),('哔哩哔哩','https://www.bilibili.com/video/BV1xx411c7mD?p=2')]:
                with self.subTest(platform=platform):
                    argv=command_for(FakeEngine(),url,options,platform)
                    self.assertEqual(argv[argv.index('--proxy')+1],options['proxy'])
                    self.assertEqual(argv[argv.index('--cookies')+1],str(cookie))
                    self.assertIn('--no-playlist',argv)
                    self.assertEqual(argv[-1],url)
                    self.assertIn(platform,argv[argv.index('--output')+1])

    def test_pinterest_pin_shortlink_and_regional_domains(self):
        from yt_dlp.extractor.pinterest import PinterestIE
        for domain in ['pinterest.com', 'pinterest.co.uk', 'pinterest.com.au', 'pinterest.de', 'pinterest.com.mx']:
            url='https://www.'+domain+'/pin/123456/'
            with self.subTest(url=url):
                self.assertEqual(platform_of(url), 'Pinterest')
                self.assertTrue(PinterestIE.suitable(normalize_url(url)))
        short='https://pin.it/abcXYZ'
        self.assertEqual(normalize_url(short), short)
        self.assertEqual(platform_of(short), 'Pinterest')

    def test_mixed_platforms_and_pinterest_lookalikes(self):
        links, errors=parse_links('https://pin.it/Abc123\nhttps://www.pinterest.com/pin/123456/\nhttps://youtu.be/abc123\nhttps://vimeo.com/123\nhttps://www.behance.net/gallery/456/test')
        self.assertFalse(errors)
        self.assertEqual([platform_of(u) for u in links], ['Pinterest','Pinterest','YouTube','Vimeo','Behance'])
        for url in ['https://pinterest.com.evil.test/pin/123', 'https://pin.it.evil.test/abc', 'https://user:pass@pin.it/abc']:
            with self.subTest(url=url),self.assertRaises(ValueError): normalize_url(url)

    def test_pinterest_missing_video_error(self):
        self.assertIn('可能是图片', human_error('ERROR: No video formats found', 'Pinterest'))
        self.assertIn('平台限制', human_error('HTTP Error 403', 'Pinterest'))

    def test_normalize_youtube_duplicates(self):
        links, errors=parse_links('https://youtu.be/abc123?si=x\nhttps://www.youtube.com/watch?v=abc123&list=xyz\nhttps://www.youtube.com/shorts/abc123')
        self.assertEqual(links,['https://www.youtube.com/watch?v=abc123'])
        self.assertFalse(errors)

    def test_reject_lookalike_domain_and_credentials(self):
        for url in ['https://vimeo.com.evil.test/12','file:///tmp/test','https://user:pw@vimeo.com/12','https://vimeo.com:8000/123']:
            with self.subTest(url=url),self.assertRaises(ValueError):normalize_url(url)

    def test_playlist_requires_explicit_option(self):
        with self.assertRaises(ValueError):normalize_url('https://www.youtube.com/playlist?list=abc')
        self.assertIn('list=abc',normalize_url('https://www.youtube.com/playlist?list=abc',True))

    def test_vimeo_private_hash_is_preserved(self):
        self.assertIn('h=abcdef',normalize_url('https://player.vimeo.com/video/123?h=abcdef&utm_source=x'))

    def test_extract_text_and_punctuation(self):
        links, errors=parse_links('参考：https://vimeo.com/123，\n请看 https://www.behance.net/gallery/456/project。')
        self.assertEqual(len(links),2);self.assertFalse(errors)
        self.assertTrue(links[0].endswith('/123'))

    def test_behance_embeds_and_native_media(self):
        page=r'''<img src="https://mir-s3-cdn-cf.behance.net/poster.jpg"><iframe src="https://player.vimeo.com/video/123?h=abcdef&amp;autoplay=1"></iframe>
        {"embed":"<iframe src=\"https:\/\/www.youtube.com\/embed\/abc123\"></iframe>"}
        <video><source src="https://mir-s3-cdn-cf.behance.net/project_modules/video/a.mp4"></video>
        <iframe src="https://player.vimeo.com/video/123?h=abcdef&amp;autoplay=0"></iframe>'''
        media=extract_behance_media(page,'https://www.behance.net/gallery/1/test')
        self.assertEqual(len(media),3,media)
        self.assertTrue(any('watch?v=abc123' in u for u in media))
        self.assertFalse(any('poster.jpg' in u for u in media))

    def test_behance_image_only_has_no_video(self):
        self.assertEqual(extract_behance_media('<img src="poster.jpg">','https://www.behance.net/gallery/1/test'),[])

    def test_invalid_options(self):
        with tempfile.TemporaryDirectory() as folder:
            for values in [{'quality':999},{'concurrency':8},{'mode':'exec'},{'proxy':'not a proxy'}]:
                with self.subTest(values=values),self.assertRaises(ValueError):validate_options(dict(folder=folder,**values))

    def test_argv_is_not_shell_and_parses_with_ytdlp(self):
        from yt_dlp import parse_options
        with tempfile.TemporaryDirectory(prefix='测试 space ') as folder:
            options=validate_options({'folder':folder})
            url='https://vimeo.com/123?text=%26calc.exe'
            argv=command_for(FakeEngine(),url,options,'Vimeo')
            self.assertEqual(argv[-2:],['--',url])
            parsed=parse_options(argv[2:])
            self.assertEqual(parsed.urls,[url])
            from yt_dlp import YoutubeDL
            YoutubeDL({'quiet':True}).build_format_selector(parsed.ydl_opts['format'])


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='fd-test-')
        self.folder=Path(self.temp.name)
        self.store=Store(self.folder/'test.sqlite3')
        self.manager=QueueManager(self.store,FakeEngine(),self.folder/'videos')
        self.options=validate_options({'folder':str(self.folder/'测试视频'),'mode':'original','concurrency':1})

    def tearDown(self):
        self.manager.stop()
        wait_for(lambda:not any(j['state'] in ACTIVE for j in self.manager.snapshot()['jobs']))
        self.store.close()
        self.temp.cleanup()

    def test_success_title_output_and_persistence(self):
        result=self.manager.add('https://vimeo.com/123',self.options)
        self.assertEqual(result['added'],1)
        job=wait_for(lambda:next((j for j in self.manager.snapshot()['jobs'] if j['state']=='completed'),None))
        self.assertIn('测试视频',job['title'])
        self.assertTrue(Path(job['files'][0]).is_file())
        self.assertEqual(self.store.jobs()[0]['state'],'completed')

    def test_pinterest_download_uses_existing_queue_and_platform_folder(self):
        result=self.manager.add('https://www.pinterest.com/pin/12345',self.options)
        self.assertEqual(result['added'],1)
        job=wait_for(lambda:next((j for j in self.manager.snapshot()['jobs'] if j['state'] in {'completed','failed'}),None))
        self.assertEqual(job['state'],'completed',job)
        self.assertEqual(job['platform'],'Pinterest')
        self.assertIn('Pinterest',Path(job['files'][0]).parts)
        self.assertTrue(Path(job['files'][0]).is_file())

    def test_new_platforms_share_existing_batch_queue(self):
        result=self.manager.add('https://www.facebook.com/reel/123456\nhttps://www.bilibili.com/video/BV1xx411c7mD\nhttps://www.instagram.com/reel/ABC123\nhttps://www.instagram.com/p/DEF456',self.options)
        self.assertEqual(result['added'],4)
        wait_for(lambda:len(self.manager.snapshot()['jobs'])==4 and all(j['state'] in {'completed','failed'} for j in self.manager.snapshot()['jobs']))
        jobs=self.manager.snapshot()['jobs']
        self.assertEqual({j['platform'] for j in jobs},{'Facebook','Instagram','哔哩哔哩'})
        self.assertTrue(all(j['state']=='completed' for j in jobs),jobs)
        for job in jobs:
            self.assertIn(job['platform'],Path(job['files'][0]).parts)
            self.assertTrue(Path(job['files'][0]).is_file())

    def test_failure_does_not_block_next_job(self):
        self.manager.add('https://vimeo.com/999\nhttps://vimeo.com/123',self.options)
        wait_for(lambda:all(j['state'] in {'failed','completed'} for j in self.manager.snapshot()['jobs']))
        states={j['url']:j['state'] for j in self.manager.snapshot()['jobs']}
        self.assertEqual(states['https://vimeo.com/999'],'failed')
        self.assertEqual(states['https://vimeo.com/123'],'completed')

    def test_pause_and_resume_real_child_process(self):
        self.manager.add('https://vimeo.com/888',self.options)
        jid=next(iter(self.manager.jobs))
        wait_for(lambda:jid in self.manager.processes)
        self.manager.action('pause',jid)
        wait_for(lambda:self.manager.jobs[jid]['state']=='paused')
        self.assertNotIn(jid,self.manager.processes)
        self.manager.action('start',jid)
        wait_for(lambda:self.manager.jobs[jid]['state']=='completed')

    def test_duplicates_are_profile_specific(self):
        self.manager.add('https://vimeo.com/123',self.options,start=False)
        self.assertEqual(self.manager.add('https://vimeo.com/123',self.options,start=False)['duplicates'],1)
        changed=dict(self.options,quality=720)
        self.assertEqual(self.manager.add('https://vimeo.com/123',changed,start=False)['added'],1)

    def test_restart_pauses_unfinished_work(self):
        self.manager.add('https://vimeo.com/123',self.options,start=False)
        jid=next(iter(self.manager.jobs))
        job=dict(self.manager.jobs[jid],state='downloading')
        self.store.save(job)
        resumed=QueueManager(self.store,FakeEngine(),self.folder,autowork=False)
        self.assertEqual(resumed.jobs[jid]['state'],'paused')

    def test_remove_does_not_delete_downloaded_file(self):
        self.manager.add('https://vimeo.com/123',self.options)
        job=wait_for(lambda:next((j for j in self.manager.snapshot()['jobs'] if j['state']=='completed'),None))
        file=Path(job['files'][0]);self.manager.action('remove',job['id'])
        self.assertTrue(file.exists());self.assertEqual(len(self.manager.jobs),0)

    def test_cancel_queued_job(self):
        self.manager.add('https://vimeo.com/123',self.options,start=False)
        jid=next(iter(self.manager.jobs));self.manager.action('cancel',jid)
        self.assertEqual(self.manager.jobs[jid]['state'],'cancelled')


class LocalMediaIntegration(unittest.TestCase):
    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg required')
    def test_real_ytdlp_download_unicode_path_and_codec_fallback_conversion(self):
        """Download our own local fixture with real yt-dlp, then verify H.264/AAC."""
        from engines import Engines
        with tempfile.TemporaryDirectory(prefix='fd-integration-') as folder:
            root=Path(folder);source=root/'source';source.mkdir()
            # VP9/Opus simulates a source that requires MP4 compatibility conversion.
            subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-y','-f','lavfi','-i','testsrc=size=160x90:rate=10','-f','lavfi','-i','sine=frequency=440:sample_rate=48000','-t','0.6','-c:v','libvpx-vp9','-c:a','libopus',str(source/'sample.webm')],check=True,capture_output=True)
            class Quiet(SimpleHTTPRequestHandler):
                def __init__(self,*a,**kw):super().__init__(*a,directory=str(source),**kw)
                def log_message(self,*a):pass
            http=ThreadingHTTPServer(('127.0.0.1',0),Quiet)
            threading.Thread(target=http.serve_forever,daemon=True).start()
            manager=QueueManager(Store(root/'jobs.sqlite3'),Engines(root,system=True),root/'downloads')
            opts=validate_options({'folder':str(root/'中文 素材'),'mode':'mp4'})
            original=command_for
            def local_command(engine,url,options,platform,referer=None):
                return original(engine,f'http://127.0.0.1:{http.server_port}/sample.webm',options,platform,referer)
            try:
                with patch('core.command_for',side_effect=local_command):
                    manager.add('https://vimeo.com/123',opts)
                    job=wait_for(lambda:next((j for j in manager.snapshot()['jobs'] if j['state'] in {'completed','failed'}),None),timeout=25)
                    self.assertEqual(job['state'],'completed',job)
                    probe=subprocess.run(['ffprobe','-v','error','-show_streams','-of','json',job['files'][0]],capture_output=True,text=True,check=True)
                    codecs={s['codec_name'] for s in json.loads(probe.stdout)['streams']}
                    self.assertEqual(codecs,{'h264','aac'})
            finally:
                manager.stop();http.shutdown();http.server_close()
                manager.store.close()


if __name__=='__main__':unittest.main()
