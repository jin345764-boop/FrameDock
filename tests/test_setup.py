import hashlib
import http.client
import json
from pathlib import Path
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import zipfile
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engines import Engines
from transport import Downloader, DownloadError, DownloadCancelled


class TransportTests(unittest.TestCase):
    def test_ssl_eof_switches_transport_and_replaces_partial_bytes(self):
        with tempfile.TemporaryDirectory() as folder:
            destination = Path(folder)/'tool.exe'
            net = Downloader()
            calls = []
            def broken(url, part, maximum, label):
                calls.append('ssl');part.write_bytes(b'partial')
                raise ssl.SSLEOFError(8,'UNEXPECTED_EOF_WHILE_READING')
            def native(url, part, maximum, label):
                calls.append('native');part.write_bytes(b'complete-file')
            with patch.object(net,'_methods',return_value=[('SSL fixture',broken),('Native fixture',native)]):
                net.download('https://github.com/tool.exe',destination,'fixture')
            self.assertEqual(calls,['ssl','native'])
            self.assertEqual(destination.read_bytes(),b'complete-file')
            self.assertFalse(destination.with_name(destination.name+'.transfer').exists())

    def test_incomplete_response_also_uses_fallback(self):
        with tempfile.TemporaryDirectory() as folder:
            net=Downloader();destination=Path(folder)/'out'
            def broken(*args):raise http.client.IncompleteRead(b'partial',10)
            def fallback(url,part,maximum,label):part.write_bytes(b'ok')
            with patch.object(net,'_methods',return_value=[('broken',broken),('fallback',fallback)]):
                net.download('https://github.com/tool',destination,'fixture')
            self.assertEqual(destination.read_bytes(),b'ok')

    def test_all_failures_preserve_existing_component(self):
        with tempfile.TemporaryDirectory() as folder:
            destination=Path(folder)/'out';destination.write_bytes(b'previous-good-version')
            net=Downloader()
            def broken(*args):raise ssl.SSLEOFError(8,'EOF')
            with patch.object(net,'_methods',return_value=[('TLS',broken)]),patch('transport.time.sleep'):
                with self.assertRaises(DownloadError) as exc:net.download('https://github.com/tool',destination,'fixture')
            self.assertIn('github.com',str(exc.exception))
            self.assertEqual(destination.read_bytes(),b'previous-good-version')

    def test_cancel_stops_before_network(self):
        cancel=threading.Event();cancel.set()
        with tempfile.TemporaryDirectory() as folder,self.assertRaises(DownloadCancelled):
            Downloader(cancel=cancel).download('https://github.com/tool',Path(folder)/'out','fixture')

    def test_native_command_keeps_certificate_verification(self):
        net=Downloader(proxy='http://127.0.0.1:7890')
        with patch.object(net,'_external') as run:
            net._curl('curl.exe','https://github.com/file',Path('file'),1000,'fixture')
        command=run.call_args.args[0]
        self.assertEqual(command[1],'-q')
        self.assertNotIn('-k',command);self.assertNotIn('--insecure',command)
        self.assertIn('--tlsv1.2',command)
        self.assertEqual(command[command.index('--proxy')+1],'http://127.0.0.1:7890')
        self.assertEqual(command[command.index('--proto-redir')+1],'=https')

    def test_real_local_http_transfer_and_size_limit(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'source.bin').write_bytes(b'our-test-data'*100)
            class Quiet(SimpleHTTPRequestHandler):
                def __init__(self,*a,**kw):super().__init__(*a,directory=str(root),**kw)
                def log_message(self,*a):pass
            server=ThreadingHTTPServer(('127.0.0.1',0),Quiet)
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                net=Downloader(windows=False,allow_http=True)
                url=f'http://127.0.0.1:{server.server_port}/source.bin'
                net.download(url,root/'copy.bin','fixture')
                self.assertEqual((root/'copy.bin').read_bytes(),(root/'source.bin').read_bytes())
                with patch('transport.time.sleep'),self.assertRaises(DownloadError):net.get(url,limit=10)
            finally:server.shutdown();server.server_close();thread.join()

    def test_production_component_sources_require_https(self):
        with self.assertRaises(ValueError):Downloader().get('http://example.com/tool')


class EngineSetupTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.engine=Engines(self.root)
        self.engine._bundled_ytdlp=lambda:None
        # Model Windows filenames without changing os.name process-wide on Linux.
        self.engine._path=lambda name:str(self.engine.root/(name+'.exe')) if (self.engine.root/(name+'.exe')).is_file() else None
    def tearDown(self):self.engine.close();self.temp.cleanup()

    def test_successful_components_survive_a_later_ssl_failure(self):
        def first(net,stage,name):
            if name=='ffmpeg':raise ssl.SSLEOFError(8,'EOF')
            path=stage/(name+'.exe');path.write_bytes(b'fixture');return [path]
        with patch.object(self.engine,'_install_component',side_effect=first):self.engine._install(False,'')
        self.assertTrue((self.engine.root/'yt-dlp.exe').exists())
        self.assertTrue((self.engine.root/'deno.exe').exists())
        self.assertIn('ffmpeg',self.engine.status()['error'])
        calls=[]
        def second(net,stage,name):
            calls.append(name);files=[]
            for binary in ('ffmpeg.exe','ffprobe.exe'):
                path=stage/binary;path.write_bytes(b'fixture');files.append(path)
            return files
        with patch.object(self.engine,'_install_component',side_effect=second):self.engine._install(False,'')
        self.assertEqual(calls,['ffmpeg'])
        self.assertTrue(self.engine.status()['complete'])

    def test_bundled_ytdlp_runs_without_system_executable(self):
        engine = Engines(self.root)
        engine._path = lambda name: None
        try:
            self.assertTrue(engine.status()['components']['yt-dlp'])
            result = subprocess.run(engine.command() + ['--version'], capture_output=True, text=True, check=True, timeout=20)
            self.assertEqual(result.stdout.strip(), '2026.12.06')
        finally:
            engine.close()

    def test_github_api_failure_can_use_official_release_checksums(self):
        digest='a'*64
        class Net:
            def get(self,url):
                if 'api.github.com' in url:raise DownloadError('SSL EOF')
                return (digest+'  yt-dlp.exe\n').encode()
        url,checksum=self.engine._release_asset(Net(),'yt-dlp/yt-dlp','yt-dlp.exe')
        self.assertEqual(url,'https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe')
        self.assertEqual(checksum,digest)

    def test_local_exe_and_zip_import(self):
        source=self.root/'offline';source.mkdir()
        binary=source/'yt-dlp.exe';binary.write_bytes(b'fixture-yt')
        (source/'SHA2-256SUMS').write_text(hashlib.sha256(binary.read_bytes()).hexdigest()+'  yt-dlp.exe\n')
        with zipfile.ZipFile(source/'ffmpeg-release-essentials.zip','w') as archive:
            archive.writestr('ffmpeg/bin/ffmpeg.exe',b'fixture-ffmpeg')
            archive.writestr('ffmpeg/bin/ffprobe.exe',b'fixture-ffprobe')
        with zipfile.ZipFile(source/'deno-x86_64-pc-windows-msvc.zip','w') as archive:archive.writestr('deno.exe',b'fixture-deno')
        with patch.object(self.engine,'_check_binary') as check:self.engine._import(source)
        self.assertEqual(check.call_count,4)
        self.assertTrue(self.engine.status()['complete'])
        self.assertEqual(self.engine.status()['error'],'')

    def test_bad_local_checksum_does_not_execute_or_replace(self):
        source=self.root/'offline';source.mkdir()
        (source/'yt-dlp.exe').write_bytes(b'wrong')
        (source/'SHA2-256SUMS').write_text('0'*64+'  yt-dlp.exe\n')
        installed=self.engine.root/'yt-dlp.exe';installed.write_bytes(b'previous-good')
        with patch.object(self.engine,'_check_binary') as check:self.engine._import(source)
        check.assert_not_called();self.assertEqual(installed.read_bytes(),b'previous-good')
        self.assertIn('校验失败',self.engine.status()['error'])

    def test_import_rejects_ambiguous_zip_members(self):
        archive=self.root/'tools.zip'
        with zipfile.ZipFile(archive,'w') as zipf:
            zipf.writestr('one/ffmpeg.exe',b'1');zipf.writestr('two/ffmpeg.exe',b'2')
        with self.assertRaises(ValueError):self.engine._extract(archive,self.root,('ffmpeg.exe',))

    def test_windows_launcher_is_x64_pe_and_error_page_is_rejected(self):
        self.engine._check_pe(Path(__file__).resolve().parents[1]/'FrameDock.exe')
        bad=self.root/'bad.exe';bad.write_bytes(b'<html>download error</html>')
        with self.assertRaises(ValueError):self.engine._check_pe(bad)


if __name__=='__main__':unittest.main()
