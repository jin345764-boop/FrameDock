"""Loopback-only UI service for FrameDock. Run with Python 3.11+."""
from __future__ import annotations
import argparse
import base64
import csv
import io
import json
import mimetypes
import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from core import ACTIVE, APP_VERSION, QueueManager, Store
from engines import Engines

ROOT = Path(__file__).resolve().parent
STATES = {"queued": "等待下载", "resolving": "解析中", "downloading": "下载中", "processing": "合并 / 转码中",
          "paused": "已暂停", "cancelled": "已取消", "failed": "下载失败", "completed": "已完成"}


def data_directory():
    if os.environ.get("FRAMEDOCK_DATA"):
        return Path(os.environ["FRAMEDOCK_DATA"])
    return Path(os.environ.get("LOCALAPPDATA", str(Path.home() / ".local" / "share"))) / "FrameDock"


def native_dialog(kind):
    if os.name != "nt":
        raise ValueError("此目录选择按钮面向 Windows；也可直接输入绝对路径。")
    common = "[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false);Add-Type -AssemblyName System.Windows.Forms;"
    if kind == "folder":
        command = common + "$d=New-Object System.Windows.Forms.FolderBrowserDialog;$d.Description='FrameDock - Select download folder';$d.ShowNewFolderButton=$true;if($d.ShowDialog() -eq 'OK'){[Console]::Write($d.SelectedPath)}"
    else:
        command = common + "$d=New-Object System.Windows.Forms.OpenFileDialog;$d.Title='FrameDock - Select Netscape cookies.txt';$d.Filter='Cookies file (*.txt)|*.txt|All files (*.*)|*.*';if($d.ShowDialog() -eq 'OK'){[Console]::Write($d.FileName)}"
    encoded = base64.b64encode(command.encode("utf-16-le")).decode("ascii")
    result = subprocess.run(["powershell.exe", "-NoProfile", "-STA", "-EncodedCommand", encoded],
        capture_output=True, encoding="utf-8", errors="replace", timeout=300, creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise ValueError("无法打开系统选择窗口，请直接输入完整路径。")
    return result.stdout.strip()


class AppServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, manager, token):
        super().__init__(address, Handler)
        self.manager, self.token = manager, token
        self.last_seen = time.time()


class Handler(BaseHTTPRequestHandler):
    server_version = "FrameDock"

    def log_message(self, *args):
        pass

    def _host_ok(self):
        return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

    def _auth(self):
        origin = self.headers.get("Origin")
        return self._host_ok() and (not origin or origin == f"http://127.0.0.1:{self.server.server_port}") and secrets.compare_digest(
            self.headers.get("X-FrameDock-Token", ""), self.server.token)

    def _send(self, code, body, content_type="application/json; charset=utf-8", extra=None):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path
        if not self._host_ok():
            self._send(403, {"error": "Invalid host"})
            return
        static = {"/": "index.html", "/app.js": "app.js", "/style.css": "style.css", "/icon.svg": "icon.svg"}
        if path in static:
            file = ROOT / "web" / static[path]
            self._send(200, file.read_bytes(), mimetypes.guess_type(file.name)[0] + "; charset=utf-8")
            return
        if not self._auth():
            self._send(403, {"error": "会话已失效，请重新双击 FrameDock.exe 打开界面。"})
            return
        self.server.last_seen = time.time()
        if path == "/api/state":
            self._send(200, self.server.manager.snapshot())
        elif path == "/api/ping":
            self._send(200, {"app": "FrameDock", "version": APP_VERSION})
        elif path == "/api/export":
            output = io.StringIO(newline="")
            writer = csv.writer(output)
            writer.writerow(["平台", "标题", "链接", "状态", "格式", "目标画质", "保存目录", "文件", "错误"])
            for job in self.server.manager.snapshot()["jobs"]:
                opts = job["options"]
                values = [job["platform"], job["title"], job["url"], STATES.get(job["state"], job["state"]), opts["mode"],
                          opts["quality"] or "最高", opts["folder"], " | ".join(job["files"]), job["error"]]
                # Prevent remote video titles from becoming spreadsheet formulas.
                writer.writerow([("'" + str(v)) if str(v).startswith(("=", "+", "-", "@", "\t", "\r")) else v for v in values])
            self._send(200, output.getvalue().encode("utf-8-sig"), "text/csv; charset=utf-8",
                       {"Content-Disposition": 'attachment; filename="FrameDock-history.csv"'})
        else:
            self._send(404, {"error": "Not found"})

    def do_POST(self):
        if not self._auth():
            self._send(403, {"error": "会话已失效，请重新启动下载器。"})
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 1_500_000:
                self._send(413, {"error": "请求内容过大。"})
                return
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict):
                raise ValueError("请求格式错误。")
            self.server.last_seen = time.time()
            manager = self.server.manager
            path = urllib.parse.urlsplit(self.path).path
            result = {"ok": True}
            if path == "/api/add":
                result = manager.add(body.get("text", ""), body.get("options", manager.settings), bool(body.get("start", True)))
            elif path == "/api/settings":
                result = manager.update_settings(body)
            elif path == "/api/action":
                if body.get("action") not in {"pause", "cancel", "start", "retry", "remove", "clear_done"}:
                    raise ValueError("无效的队列操作。")
                manager.action(body["action"], body.get("id"))
            elif path == "/api/browse":
                result = {"path": native_dialog("cookies" if body.get("kind") == "cookies" else "folder")}
            elif path == "/api/open":
                jid = body.get("id")
                if jid:
                    job = next((j for j in manager.snapshot()["jobs"] if j["id"] == jid), None)
                    if not job:
                        raise ValueError("任务不存在。")
                    existing = [Path(p) for p in job["files"] if Path(p).is_file()]
                    target = existing[0] if existing and body.get("file") else Path(job["options"]["folder"])
                    if existing and not body.get("file"):
                        target = existing[0].parent
                    if target.is_file() and target.suffix.lower() not in {".mp4", ".mkv", ".webm", ".mov", ".mp3", ".m4a", ".opus", ".aac", ".ogg", ".flac"}:
                        raise ValueError("此文件类型不能从下载器打开。")
                else:
                    target = Path(manager.settings["folder"])
                    target.mkdir(parents=True, exist_ok=True)
                if not target.exists():
                    raise ValueError("目录或文件已被移动。")
                if os.name == "nt":
                    os.startfile(str(target))
                else:
                    subprocess.Popen(["xdg-open", str(target)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            elif path == "/api/engine":
                if any(j["state"] in ACTIVE for j in manager.snapshot()["jobs"]):
                    raise ValueError("请先暂停正在下载的任务，再更新组件。")
                manager.engine.install(bool(body.get("update")), manager.settings.get("proxy", ""))
            elif path == "/api/engine-import":
                if any(j["state"] in ACTIVE for j in manager.snapshot()["jobs"]):
                    raise ValueError("请先暂停正在下载的任务，再导入组件。")
                manager.engine.import_folder(str(body.get("folder", "")))
            elif path == "/api/engine-cancel":
                manager.engine.cancel_install()
            elif path == "/api/shutdown":
                manager.stop()
                threading.Thread(target=self.server.shutdown, daemon=True).start()
            else:
                self._send(404, {"error": "Not found"})
                return
            self._send(200, result)
        except (ValueError, TypeError, KeyError, OSError, subprocess.SubprocessError) as exc:
            self._send(400, {"error": str(exc)[:1000]})
        except Exception:
            self._send(500, {"error": "操作失败，请重试。"})


def acquire_instance(data):
    handle = open(data / "instance.lock", "a+b")
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            handle.write(b"0")
            handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return handle
    except OSError:
        handle.close()
        return None


def reopen_instance(data, open_browser=True):
    try:
        info = json.loads((data / "instance.json").read_text())
        if not isinstance(info["port"], int) or not 1024 <= info["port"] <= 65535:
            return False
        url = f"http://127.0.0.1:{info['port']}"
        request = urllib.request.Request(url + "/api/ping", headers={"X-FrameDock-Token": info["token"]})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(request, timeout=3) as response:
            if json.load(response).get("app") != "FrameDock":
                return False
        if open_browser:
            webbrowser.open(url + "/#token=" + info["token"])
        return True
    except Exception:
        return False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-open", action="store_true")
    parser.add_argument("--system-tools", action="store_true", help="Developer mode: use installed yt-dlp/ffmpeg")
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()
    data = data_directory()
    data.mkdir(parents=True, exist_ok=True)
    lock = acquire_instance(data)
    if not lock:
        if not reopen_instance(data, open_browser=not args.no_open):
            print("FrameDock is starting. Please try again in a few seconds.")
        return
    engine = Engines(data, args.system_tools)
    manager = QueueManager(Store(data / "downloads.sqlite3"), engine, Path.home() / "Downloads" / "FrameDock")
    server = AppServer(("127.0.0.1", args.port), manager, secrets.token_urlsafe(32))
    info = {"port": server.server_port, "token": server.token, "pid": os.getpid()}
    (data / "instance.json").write_text(json.dumps(info), encoding="utf-8")
    url = f"http://127.0.0.1:{server.server_port}/#token={server.token}"
    print("FrameDock local interface is ready.", flush=True)
    if not args.no_open:
        webbrowser.open(url)
    if os.name == "nt" and not engine.ready():
        engine.install(proxy=manager.settings.get("proxy", ""))

    def idle_check():
        while not manager.stopping:
            time.sleep(15)
            jobs = manager.snapshot()["jobs"]
            if time.time() - server.last_seen > 15 * 60 and not engine.status()["busy"] and not any(
                    j["state"] in ACTIVE or j["state"] == "queued" for j in jobs):
                manager.stop()
                server.shutdown()
                return
    threading.Thread(target=idle_check, daemon=True).start()
    try:
        server.serve_forever(poll_interval=0.3)
    except KeyboardInterrupt:
        manager.stop()
    finally:
        manager.stop()
        engine.close()
        server.server_close()
        (data / "instance.json").unlink(missing_ok=True)
        lock.close()


if __name__ == "__main__":
    main()
