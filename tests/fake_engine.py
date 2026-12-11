"""Local process fixture: deterministic success, failure, and interruptible work."""
import json
from pathlib import Path
import sys
import time

args = sys.argv[1:]
url = args[-1]
if url.endswith('/999'):
    print('ERROR: fixture download failed', flush=True)
    sys.exit(2)
template = args[args.index('--output') + 1]
title = '测试视频 Chinese ✓'
print('FD_TITLE:' + json.dumps(title, ensure_ascii=False), flush=True)
for index in range(30 if url.endswith('/888') else 4):
    print('FD_PROGRESS:' + json.dumps({'downloaded_bytes':index*10, 'total_bytes':300, 'speed':1048576,'eta':3}),flush=True)
    time.sleep(.1)
path = Path(template.replace('%(title).100B', title).replace('%(autonumber)03d','001').replace('%(id)s',url.rsplit('/',1)[-1]).replace('%(ext)s','mp4'))
path.parent.mkdir(parents=True,exist_ok=True)
path.write_bytes(b'fixture-video')
print('FD_FILE:'+json.dumps(str(path),ensure_ascii=False),flush=True)
