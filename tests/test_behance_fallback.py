import io
import hashlib
import re
import shutil
import subprocess
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import QueueManager, Store, behance_output_template, validate_options
from test_core import FakeEngine, wait_for


class ProcessFixture:
    def __init__(self, lines, code=0):
        self.stdout = io.StringIO(lines)
        self.code = code
    def wait(self, timeout=None): return self.code
    def poll(self): return self.code


class BehanceFallbackTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.store = Store(self.root / 'queue.sqlite3')
        self.manager = QueueManager(self.store, FakeEngine(), self.root / 'output')
        self.options = validate_options({'folder':str(self.root/'output'),'mode':'original', 'proxy':'http://127.0.0.1:7890'})
        self.url = 'https://www.behance.net/gallery/251281915/Microsoft-Surface-Pro'

    def tearDown(self):
        self.manager.stop()
        wait_for(lambda: all(j['state'] not in {'resolving','downloading','processing'} for j in self.manager.snapshot()['jobs']))
        self.store.close()
        self.temp.cleanup()

    def test_blocked_project_uses_fallback_and_download_queue(self):
        with patch('core.resolve_behance', side_effect=ValueError('Behance 返回 403')), \
             patch.object(self.manager, '_gallery_resolve', return_value=['https://vimeo.com/123']) as fallback:
            self.manager.add(self.url, self.options)
            job = wait_for(lambda: next((j for j in self.manager.snapshot()['jobs'] if j['state'] in {'completed','failed'}), None))
        self.assertEqual(job['state'], 'completed', job)
        self.assertTrue(Path(job['files'][0]).is_file())
        self.assertEqual(fallback.call_args.args[1], self.url)
        self.assertEqual(fallback.call_args.args[2]['proxy'], self.options['proxy'])

    def test_extractor_output_keeps_supported_video_and_ignores_other_hosts(self):
        self.manager.add(self.url, self.options, start=False)
        jid = next(iter(self.manager.jobs))
        output = ('ytdl:https://cdn.behance.net/a/master.m3u8?token=secret\n'
                  'https://cdn.behance.net/a/master.m3u8?token=secret\n'
                  'https://127.0.0.1/admin\n'
                  'https://unrelated.invalid/video.mp4\n')
        with patch.object(self.manager, '_spawn', return_value=ProcessFixture(output)) as spawn:
            result = self.manager._gallery_resolve(jid, self.url, self.options)
        self.assertEqual(result, ['https://cdn.behance.net/a/master.m3u8?token=secret'])
        command = spawn.call_args.args[1]
        self.assertIn('--proxy', command)
        self.assertEqual(command[-2:], ['--', self.url])
        self.assertIn('extractor.behance.modules=video,embed', command)

    def test_master_sources_save_to_distinct_files_without_overwriting_older_video(self):
        urls = ['https://cdn.behance.net/one/master', 'https://cdn.behance.net/two/master', 'https://cdn.behance.net/three/master']
        old = self.root / 'output' / 'Behance' / 'ORIGINAL-1080p' / 'master [master].mp4'
        old.parent.mkdir(parents=True)
        old.write_bytes(b'old-file-must-not-change')
        with patch('core.resolve_behance', return_value=urls):
            self.manager.add(self.url, self.options)
            job = wait_for(lambda: next((j for j in self.manager.snapshot()['jobs'] if j['state'] in {'completed','failed'}), None))
        self.assertEqual(job['state'], 'completed', job)
        self.assertEqual(len(job['files']), 3)
        self.assertEqual(len(set(job['files'])), 3)
        self.assertTrue(all(Path(file).is_file() for file in job['files']))
        self.assertTrue(all('Behance_251281915' in Path(file).parts for file in job['files']))
        self.assertIn('3 个视频源', job['title'])
        self.assertEqual(old.read_bytes(), b'old-file-must-not-change')
        other_project = 'https://www.behance.net/gallery/987654/Other'
        self.assertNotEqual(behance_output_template(self.options, self.url, urls[0], 1), behance_output_template(self.options, other_project, urls[0], 1))
        self.assertNotEqual(behance_output_template(self.options, self.url, urls[0], 1), behance_output_template(self.options, self.url, urls[1], 1))

    def test_real_bundled_extractor_identifies_native_video_rendition(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'vendor'))
        from gallery_dl.extractor.behance import BehanceGalleryExtractor
        match = re.match(BehanceGalleryExtractor.pattern, self.url)
        self.assertIsNotNone(match)
        extractor = BehanceGalleryExtractor(match)
        extractor.modules = {'video', 'embed'}
        module = {'__typename':'VideoModule', 'videoData':{'renditions':[
            {'url':'https://cdn.behance.net/video/low.mp4'},
            {'url':'https://cdn.behance.net/video/high.mp4'}]}}
        result = extractor.get_images({'modules':[module]})
        self.assertEqual(result[0][0], 'https://cdn.behance.net/video/high.mp4')


class RealMasterVideoTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg required')
    def test_three_real_same_named_media_save_as_three_distinct_files(self):
        from engines import Engines
        with tempfile.TemporaryDirectory(prefix='fd-master-') as folder:
            root=Path(folder)
            for index, color in enumerate(('red','green','blue'), 1):
                source=root/'fixtures'/str(index)
                source.mkdir(parents=True)
                subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-y','-f','lavfi','-i',
                    f'color=c={color}:size=96x64:rate=10','-t','0.5','-c:v','libx264','-pix_fmt','yuv420p',
                    '-f','hls','-hls_time','1','-hls_segment_filename',str(source/'segment%03d.ts'),
                    str(source/'master.m3u8')],check=True,capture_output=True)
            class Quiet(SimpleHTTPRequestHandler):
                def __init__(self,*a,**kw):super().__init__(*a,directory=str(root/'fixtures'),**kw)
                def log_message(self,*a):pass
            server=ThreadingHTTPServer(('127.0.0.1',0),Quiet)
            threading.Thread(target=server.serve_forever,daemon=True).start()
            manager=QueueManager(Store(root/'jobs.sqlite3'),Engines(root,system=True),root/'downloads')
            options=validate_options({'folder':str(root/'downloads'),'mode':'original'})
            sources=[f'http://127.0.0.1:{server.server_port}/{index}/master.m3u8' for index in range(1,4)]
            try:
                with patch('core.resolve_behance',return_value=sources):
                    manager.add('https://www.behance.net/gallery/123456/Test-Project',options)
                    job=wait_for(lambda:next((j for j in manager.snapshot()['jobs'] if j['state'] in {'completed','failed'}),None),timeout=30)
                self.assertEqual(job['state'],'completed',job)
                self.assertEqual(len(job['files']),3,job)
                self.assertEqual(len({hashlib.sha256(Path(file).read_bytes()).hexdigest() for file in job['files']}),3)
                self.assertTrue(all('Behance_123456' in Path(file).parts for file in job['files']))
            finally:
                manager.stop();server.shutdown();server.server_close();manager.store.close()


if __name__ == '__main__': unittest.main()
