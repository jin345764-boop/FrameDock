"""Run the bundled official yt-dlp wheel with FrameDock's Python runtime."""
import runpy
import sys
from pathlib import Path

wheel = Path(__file__).resolve().parent / 'vendor' / 'yt_dlp-2026.12.6-py3-none-any.whl'
sys.path.insert(0, str(wheel))
runpy.run_module('yt_dlp', run_name='__main__')
