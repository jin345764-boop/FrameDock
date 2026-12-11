"""Local UI integration fixture; workers stay paused, so no third-party requests."""
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import AppServer
from core import QueueManager, Store
from test_core import FakeEngine

class UIEngine(FakeEngine):
    message='Fixture components ready'
    def status(self):
        return {'ready':True,'busy':False,'error':'','warning':'','message':self.message,'components':dict.fromkeys(['yt-dlp','ffmpeg','ffprobe','deno'],True)}
    def import_folder(self,folder):self.message='Imported: '+folder
    def cancel_install(self):self.message='Configuration stopped'

with tempfile.TemporaryDirectory() as folder:
    root=Path(folder)
    manager=QueueManager(Store(root/'db.sqlite3'),UIEngine(),root/'downloads',autowork=False)
    server=AppServer(('127.0.0.1',0),manager,'ui-test-token')
    print(json.dumps({'port':server.server_port,'token':server.token}),flush=True)
    try:server.serve_forever()
    finally:server.server_close();manager.store.close()
