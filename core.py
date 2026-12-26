"""FrameDock's local queue and yt-dlp adapter. Python standard library only."""
from __future__ import annotations

import copy
import ctypes
import hashlib
import html
import http.cookiejar
import json
import os
from pathlib import Path
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from html.parser import HTMLParser

APP_VERSION = "1.0.10"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"
ACTIVE = {"resolving", "downloading", "processing"}
PINTEREST_SUFFIXES = ("com", "fr", "de", "ch", "jp", "cl", "ca", "it", "co.uk", "nz", "ru",
                      "com.au", "at", "pt", "co.kr", "es", "com.mx", "dk", "ph", "th", "com.uy",
                      "co", "nl", "info", "kr", "ie", "vn", "com.vn", "ec", "mx", "in", "pe",
                      "co.at", "hu", "co.in", "co.nz", "id", "com.ec", "com.py", "tw", "be",
                      "uk", "com.bo", "com.pe")
DOMAINS = {"YouTube": ("youtube.com", "youtu.be", "youtube-nocookie.com"),
           "Vimeo": ("vimeo.com", "vimeopro.com"), "Behance": ("behance.net",),
           "Pinterest": ("pin.it",) + tuple("pinterest." + suffix for suffix in PINTEREST_SUFFIXES),
           "Facebook": ("facebook.com", "fb.watch"),
           "Instagram": ("instagram.com",),
           "哔哩哔哩": ("bilibili.com", "b23.tv", "bilibili.tv")}


def platform_of(url):
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    for name, domains in DOMAINS.items():
        if any(host == domain or host.endswith("." + domain) for domain in domains):
            return name
    return None


def normalize_url(value, playlist=False):
    value = value.strip().rstrip(".,，。;；!！)）]】>\"'")
    parsed = urllib.parse.urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not platform_of(value):
        raise ValueError("请输入 YouTube、Vimeo、Behance、Pinterest、Facebook、Instagram 或哔哩哔哩的完整 http/https 链接。")
    if parsed.username or parsed.password or parsed.port not in {None, 80, 443}:
        raise ValueError("链接中不能包含账号、密码或自定义端口。")
    host = parsed.hostname.lower()
    query = urllib.parse.parse_qs(parsed.query)
    if platform_of(value) in {"Facebook", "Instagram", "哔哩哔哩"}:
        # Preserve sharing parameters and Bilibili's p= selector.
        if host == "m.bilibili.com" and parsed.path.startswith('/video/'):
            host = "www.bilibili.com"
        if host in {"instagram.com", "m.instagram.com"}:
            host = "www.instagram.com"
        return urllib.parse.urlunsplit(("https", host, parsed.path or "/", parsed.query, ""))
    if platform_of(value) == "YouTube":
        video_id = query.get("v", [""])[0]
        if host == "youtu.be":
            video_id = parsed.path.strip("/").split("/")[0]
        match = re.match(r"/(?:shorts|embed|live)/([^/]+)", parsed.path)
        if match:
            video_id = match[1]
        if video_id and not playlist:
            return "https://www.youtube.com/watch?" + urllib.parse.urlencode({"v": video_id})
        if parsed.path.rstrip("/") == "/playlist" and not playlist:
            raise ValueError("这是播放列表链接，请先勾选“展开播放列表”。")
    clean_query = [(k, v) for k, values in query.items()
                   if k not in {"si", "feature", "share", "from", "ref", "tracking_source"}
                   and not k.startswith("utm_") for v in values]
    return urllib.parse.urlunsplit(("https", host, parsed.path or "/", urllib.parse.urlencode(clean_query), ""))


def parse_links(text, playlist=False):
    if not isinstance(text, str) or len(text) > 1_000_000:
        raise ValueError("链接文本过长，请分批导入。")
    raw = re.findall(r"https?://[^\s<>\"“”]+", text)
    valid, errors, seen = [], [], set()
    for value in raw:
        try:
            url = normalize_url(value, playlist)
            if url not in seen:
                seen.add(url)
                valid.append(url)
        except (ValueError, TypeError) as exc:
            errors.append({"url": value[:300], "error": str(exc)})
    if len(valid) > 1000:
        raise ValueError("每批最多添加 1000 个不同链接。")
    if not raw and text.strip():
        errors.append({"url": text[:150], "error": "没有找到完整链接，请连同 https:// 一起复制。"})
    return valid, errors


def validate_options(raw):
    mode = raw.get("mode", "mp4")
    if mode not in {"mp4", "original", "mp3"}:
        raise ValueError("无效的下载格式。")
    quality = int(raw.get("quality", 1080))
    if quality not in {0, 720, 1080, 1440, 2160}:
        raise ValueError("无效的画质。")
    concurrency = int(raw.get("concurrency", 2))
    if not 1 <= concurrency <= 5:
        raise ValueError("同时下载数量应为 1 到 5。")
    folder = str(raw.get("folder", "")).strip()
    if not folder or not Path(folder).expanduser().is_absolute():
        raise ValueError("请选择一个完整的本地保存目录。")
    if len(folder) > 200:
        raise ValueError("保存路径过长，请选一个更短的目录。")
    proxy = str(raw.get("proxy", "")).strip()
    if proxy:
        p = urllib.parse.urlsplit(proxy)
        if p.scheme not in {"http", "https", "socks5", "socks5h"} or not p.hostname:
            raise ValueError("代理格式示例：http://127.0.0.1:7890。")
    cookies = str(raw.get("cookies", "")).strip()
    if cookies and not Path(cookies).is_file():
        raise ValueError("Cookies 文件不存在，请重新选择 cookies.txt。")
    return {"mode": mode, "quality": quality, "concurrency": concurrency,
            "folder": str(Path(folder).expanduser().resolve()), "proxy": proxy,
            "cookies": cookies, "playlist": bool(raw.get("playlist", False))}


class Store:
    def __init__(self, path):
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, payload TEXT NOT NULL)")
        self.db.execute("CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY, payload TEXT NOT NULL)")
        self.db.commit()

    def jobs(self):
        with self.lock:
            return sorted((json.loads(row[0]) for row in self.db.execute("SELECT payload FROM jobs")), key=lambda j: j["created"])

    def save(self, job):
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO jobs VALUES (?,?)", (job["id"], json.dumps(job, ensure_ascii=False)))
            self.db.commit()

    def delete(self, job_id):
        with self.lock:
            self.db.execute("DELETE FROM jobs WHERE id=?", (job_id,))
            self.db.commit()

    def settings(self, default):
        with self.lock:
            row = self.db.execute("SELECT payload FROM settings WHERE id=1").fetchone()
            return dict(default, **json.loads(row[0])) if row else default

    def save_settings(self, options):
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO settings VALUES (1,?)", (json.dumps(options),))
            self.db.commit()

    def close(self):
        with self.lock:
            self.db.close()


class _MediaHTML(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.urls = []

    def handle_starttag(self, tag, attrs):
        if tag not in {"iframe", "video", "source", "embed"}:
            return
        for key, value in attrs:
            if key in {"src", "data-src", "data-original"} and value:
                self.urls.append(value)


def extract_behance_media(content, base_url):
    """Inspect media markup and embedded JSON; never collect poster/thumbnail files."""
    candidates = []
    decoded = html.unescape(content).replace("\\/", "/")
    decoded = re.sub(r"\\u00([0-9a-fA-F]{2})", lambda m: chr(int(m[1], 16)), decoded)
    # JSON-escaped iframe attributes occur in Behance's application state.
    markup = decoded.replace('\\"', '"')
    parser = _MediaHTML()
    parser.feed(markup)
    candidates.extend(parser.urls)
    candidates += re.findall(r"(?:https?:)?//(?:player\.)?vimeo\.com/(?:video/)?\d+[^\s\"'<>\\]*", decoded)
    candidates += re.findall(r"(?:https?:)?//(?:www\.)?(?:youtube(?:-nocookie)?\.com/(?:embed/|watch\?v=)|youtu\.be/)[^\s\"'<>\\]+", decoded)
    candidates += re.findall(r"https?://[^\s\"'<>\\]+?\.(?:mp4|m3u8|webm|mov)(?:\?[^\s\"'<>\\]*)?", decoded, re.I)
    output, seen = [], set()
    for candidate in candidates:
        candidate = html.unescape(urllib.parse.urljoin(base_url, candidate))
        parsed = urllib.parse.urlsplit(candidate)
        if parsed.scheme not in {"https", "http"} or parsed.username or parsed.password:
            continue
        platform = platform_of(candidate)
        if platform in {"Vimeo", "YouTube"}:
            candidate = normalize_url(candidate)
            if "vimeo.com" in candidate:
                # Autoplay/UI parameters do not identify media; h is the unlisted-video key.
                q = urllib.parse.parse_qs(urllib.parse.urlsplit(candidate).query)
                candidate = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path,
                    urllib.parse.urlencode({"h": q["h"][0]}) if "h" in q else "", ""))
        elif not re.search(r"\.(mp4|m3u8|webm|mov)(?:\?|$)", candidate, re.I):
            continue
        else:
            host = (parsed.hostname or "").lower()
            if not any(host == d or host.endswith("." + d) for d in
                       ("behance.net", "adobe.com", "adobestreaming.com", "akamaized.net", "cloudfront.net", "vimeocdn.com")):
                continue
        if candidate not in seen:
            seen.add(candidate)
            output.append(candidate)
    return output


def resolve_behance(url, options):
    jar = http.cookiejar.MozillaCookieJar()
    if options.get("cookies"):
        jar.load(options["cookies"], ignore_discard=True, ignore_expires=False)
    handlers = [urllib.request.HTTPCookieProcessor(jar)]
    if options.get("proxy"):
        if options["proxy"].startswith("socks"):
            # yt-dlp supports SOCKS; stdlib's page resolver does not. Generic extractor handles it.
            return [url]
        handlers.append(urllib.request.ProxyHandler({"https": options["proxy"], "http": options["proxy"]}))
    opener = urllib.request.build_opener(*handlers)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html"})
    try:
        with opener.open(request, timeout=25) as response:
            content = response.read(12_000_001)
            if len(content) > 12_000_000:
                raise ValueError("作品页过大，请复制页内的原视频链接下载。")
            media = extract_behance_media(content.decode("utf-8", "replace"), url)
    except urllib.error.HTTPError as exc:
        if exc.code in {401, 403, 429}:
            raise ValueError("Behance 拒绝访问此页面。请确认浏览器可访问，或复制作品内的 Vimeo / YouTube 原视频链接。") from exc
        raise
    # yt-dlp's generic extractor is a final attempt for other supported embed markup.
    return media or [url]


def profile_dir(options, platform):
    height = str(options["quality"]) + "p" if options["quality"] else "best"
    profile = "MP3" if options["mode"] == "mp3" else options["mode"].upper() + "-" + height
    return Path(options["folder"]) / platform / profile


def behance_output_template(options, project_url, media_url, index):
    """Keep common master.m3u8 names separate across projects, sources and playlist entries."""
    match = re.search(r"/gallery/(\d+)", urllib.parse.urlsplit(project_url).path)
    project_id = match.group(1) if match else hashlib.sha256(project_url.encode()).hexdigest()[:12]
    media_id = hashlib.sha256(media_url.encode()).hexdigest()[:12]
    name = f"Behance_{project_id}_视频{index:03}_{media_id}-%(autonumber)03d [%(id)s].%(ext)s"
    return str(profile_dir(options, "Behance") / f"Behance_{project_id}" / name)


def behance_display_title(project_url, count):
    parts = urllib.parse.urlsplit(project_url).path.strip('/').split('/')
    project = urllib.parse.unquote(parts[2]).replace('-', ' ') if len(parts) >= 3 else ''
    if not project:
        project = ('作品 ' + parts[1]) if len(parts) >= 2 else '作品'
    return f"{project[:100]} · {count} 个视频源"


def command_for(engine, url, options, platform, referer=None):
    folder = profile_dir(options, platform)
    args = list(engine.command()) + ["--ignore-config", "--no-colors", "--newline", "--encoding", "utf-8",
        "--no-simulate", "--progress", "--progress-delta", "0.4", "--continue", "--part", "--no-overwrites",
        "--socket-timeout", "25", "--retries", "3", "--fragment-retries", "3", "--concurrent-fragments", "3",
        "--windows-filenames", "--trim-filenames", "170", "--no-mtime", "--no-restrict-filenames",
        "--ffmpeg-location", str(Path(engine.ffmpeg()).parent),
        "--progress-template", "download:FD_PROGRESS:%(progress)j",
        "--print", "before_dl:FD_TITLE:%(title)j", "--print", "after_move:FD_FILE:%(filepath)j",
        "--output", str(folder / "%(title).100B [%(id)s].%(ext)s"),
        "--yes-playlist" if options.get("playlist") or platform == "Behance" else "--no-playlist"]
    deno = engine.deno()
    if deno:
        args += ["--js-runtimes", "deno:" + deno]
    if options.get("proxy"):
        args += ["--proxy", options["proxy"]]
    if options.get("cookies"):
        args += ["--cookies", options["cookies"]]
    if referer:
        args += ["--referer", referer]
    mode, height = options["mode"], options["quality"]
    # Native Behance/direct sources may omit height; do not reject them solely for missing metadata.
    limit = "[height<=?" + str(height) + "]" if height else ""
    if mode == "mp3":
        args += ["-f", "ba/b", "-x", "--audio-format", "mp3", "--audio-quality", "0"]
    elif mode == "mp4":
        selector = ("bv*[vcodec~='^(avc1|h264)']" + limit + "+ba[ext=m4a]/"
                    "b[vcodec~='^(avc1|h264)']" + limit + "/bv*" + limit + "+ba/b" + limit)
        args += ["-f", selector, "--merge-output-format", "mp4", "--remux-video", "mp4"]
    else:
        args += ["-f", "bv*" + limit + "+ba/b" + limit, "--merge-output-format", "mkv"]
    # No shell and explicit end-of-options; pasted text can never become command flags.
    return args + ["--", url]


def human_error(text, platform):
    lower = text.lower()
    if "requested format is not available" in lower:
        return "没有符合当前画质的源，请切换“最高可用画质”后重试。"
    if "drm" in lower:
        return "此视频使用 DRM 保护，下载器无法处理。"
    if any(s in lower for s in ("sign in", "login", "private video", "password", "cookies", "not a bot")):
        return "视频需要登录、密码或身份验证。可在设置中选择你自己的 cookies.txt，或使用有访问权限的公开视频链接。"
    if any(s in lower for s in ("timed out", "unable to download webpage", "getaddrinfo", "connection refused", "network is unreachable")):
        return "网络连接失败。请先确认浏览器能播放原视频，检查设置中的代理地址后重试。"
    if "403" in lower or "429" in lower:
        return "平台限制了请求。请更新下载组件、稍后重试，并确认原链接可正常播放。"
    if platform == "Facebook" and any(s in lower for s in ("cannot parse data", "no video formats", "unsupported url")):
        return "未能解析 Facebook 视频。可能需要登录、视频受限或页面暂不兼容；请确认可播放并查看任务详情。"
    if platform == "Instagram" and any(s in lower for s in ("cannot parse data", "no video formats", "unsupported url", "unable to extract")):
        return "未能解析 Instagram 视频。请确认链接是视频或 Reels；分享短链可尝试打开后复制完整链接。部分内容需要登录或受到平台限制。"
    if platform == "哔哩哔哩" and any(s in lower for s in ("precondition failed", "unable to extract", "no video formats")):
        return "未能解析哔哩哔哩视频。可能需要登录、视频受限或页面暂不兼容；请确认可播放并查看任务详情。"
    if platform == "Pinterest" and any(s in lower for s in ("no video formats", "no video found")):
        return "没有检测到可下载的视频。该 Pin 可能是图片，或视频暂时无法访问。"
    if platform == "Behance" and any(s in lower for s in ("unsupported url", "no video", "not found")):
        return "未识别到作品页中的视频。页面可能只有图片，或嵌入方式不受支持；可复制页内 Vimeo / YouTube 原视频链接。"
    lines = [s.strip() for s in text.splitlines() if "ERROR" in s]
    return (lines[-1] if lines else text.strip())[-550:] or "下载未成功，打开任务详情查看日志。"


class QueueManager:
    def __init__(self, store, engine, default_folder, autowork=True):
        self.store, self.engine = store, engine
        self.condition = threading.Condition(threading.RLock())
        self.jobs = {job["id"]: job for job in store.jobs()}
        self.processes, self.actions = {}, {}
        self.stopping = False
        self.settings = store.settings({"folder": str(default_folder), "mode": "mp4", "quality": 1080,
            "concurrency": 2, "proxy": "", "cookies": "", "playlist": False})
        for job in self.jobs.values():
            if job["state"] in ACTIVE or job["state"] == "queued":
                job.update(state="paused", speed="", eta="", error="上次关闭时尚未完成，点击继续可断点续传。")
                store.save(job)
        if autowork:
            for _ in range(5):
                threading.Thread(target=self._worker, daemon=True).start()

    def snapshot(self):
        with self.condition:
            return {"jobs": copy.deepcopy(list(self.jobs.values())), "settings": dict(self.settings),
                    "engine": self.engine.status(), "version": APP_VERSION}

    def update_settings(self, raw):
        options = validate_options(raw)
        Path(options["folder"]).mkdir(parents=True, exist_ok=True)
        with self.condition:
            self.settings = options
            self.store.save_settings(options)
            self.condition.notify_all()
        return options

    def add(self, text, raw, start=True):
        options = self.update_settings(raw)
        urls, errors = parse_links(text, options["playlist"])
        added, duplicate = 0, 0
        with self.condition:
            if len(self.jobs) + len(urls) > 5000:
                raise ValueError("队列记录已接近 5000 条，请先清理已完成记录。")
            def key(url, opts):
                return (url, opts["folder"], opts["mode"], 0 if opts["mode"] == "mp3" else opts["quality"], opts["playlist"])
            existing = {key(j["url"], j["options"]) for j in self.jobs.values() if j["state"] != "cancelled"}
            for url in urls:
                if key(url, options) in existing:
                    duplicate += 1
                    continue
                job = {"id": uuid.uuid4().hex, "url": url, "platform": platform_of(url),
                    "title": "等待解析视频标题", "state": "queued" if start else "paused", "progress": 0,
                    "speed": "", "eta": "", "error": "", "files": [], "logs": [], "options": dict(options),
                    "created": time.time(), "updated": time.time(), "item": 0, "items": 1}
                self.jobs[job["id"]] = job
                self.store.save(job)
                existing.add(key(url, options))
                added += 1
            self.condition.notify_all()
        return {"added": added, "duplicates": duplicate, "errors": errors}

    def _patch(self, job_id, **fields):
        with self.condition:
            job = self.jobs[job_id]
            job.update(fields, updated=time.time())
            self.store.save(job)
            self.condition.notify_all()

    def _log(self, job_id, line):
        with self.condition:
            job = self.jobs[job_id]
            # Avoid persisting authentication query strings emitted by a remote site.
            safe = re.sub(r"(?i)([?&](?:token|signature|key|auth|policy|h)=)[^\s&]+", r"\1[hidden]", line)
            job["logs"] = (job["logs"] + [safe[-1800:]])[-140:]

    def _kill(self, process):
        if process.poll() is not None:
            return
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                               capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=12)
            else:
                os.killpg(process.pid, signal.SIGTERM)
        except (OSError, subprocess.TimeoutExpired):
            try:
                process.kill()
            except OSError:
                pass

    def action(self, action, job_id=None):
        targets = []
        with self.condition:
            jobs = [self.jobs[job_id]] if job_id and job_id in self.jobs else list(self.jobs.values()) if job_id is None else []
            if job_id and not jobs:
                raise ValueError("任务不存在。")
            for job in jobs:
                state, jid = job["state"], job["id"]
                if action in {"pause", "cancel"} and (state in ACTIVE or state == "queued" or (action == "cancel" and state == "paused")):
                    requested = "paused" if action == "pause" else "cancelled"
                    if state in ACTIVE:
                        self.actions[jid] = requested
                        # Keep the active state until the worker exits, so it still owns its slot.
                        job["error"] = "正在暂停…" if action == "pause" else "正在取消…"
                        if jid in self.processes:
                            targets.append(self.processes[jid])
                    else:
                        job.update(state=requested, speed="", eta="", error="")
                    self.store.save(job)
                elif action in {"start", "retry"} and state in ({"paused", "queued"} if action == "start" else {"failed", "cancelled"}):
                    job.update(state="queued", error="", speed="", eta="")
                    # Apply any newly selected proxy/cookies to a resumed job.
                    job["options"].update(proxy=self.settings["proxy"], cookies=self.settings["cookies"])
                    self.actions.pop(jid, None)
                    self.store.save(job)
                elif action == "remove" and state not in ACTIVE:
                    self.store.delete(jid)
                    del self.jobs[jid]
                elif action == "clear_done" and state == "completed":
                    self.store.delete(jid)
                    del self.jobs[jid]
            self.condition.notify_all()
        for process in targets:
            self._kill(process)

    def _worker(self):
        while True:
            with self.condition:
                if self.stopping:
                    return
                active_count = sum(j["state"] in ACTIVE for j in self.jobs.values())
                job = next((j for j in self.jobs.values() if j["state"] == "queued"), None)
                if not job or active_count >= self.settings["concurrency"] or not self.engine.ready():
                    self.condition.wait(timeout=0.5)
                    continue
                job.update(state="resolving", error="", speed="", eta="")
                self.store.save(job)
                jid = job["id"]
            try:
                self._run_job(jid)
            except Exception as exc:
                with self.condition:
                    action = self.actions.pop(jid, None)
                if action:
                    self._patch(jid, state=action, speed="", eta="", error="")
                else:
                    self._log(jid, str(exc))
                    self._patch(jid, state="failed", speed="", eta="", error=human_error(str(exc), job["platform"]))
            finally:
                with self.condition:
                    self.processes.pop(jid, None)
                    self.condition.notify_all()

    def _cancelled(self, jid):
        with self.condition:
            action = self.actions.get(jid)
        if action:
            raise RuntimeError("Task interrupted")

    def _spawn(self, jid, args):
        kwargs = {"stdout": subprocess.PIPE, "stderr": subprocess.STDOUT, "stdin": subprocess.DEVNULL,
                  "text": True, "encoding": "utf-8", "errors": "replace", "bufsize": 1}
        if os.name == "nt":
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            kwargs["start_new_session"] = True
        with self.condition:
            self._cancelled(jid)
            process = subprocess.Popen(args, **kwargs)
            self.processes[jid] = process
        return process

    def _gallery_resolve(self, jid, project_url, options):
        """Extract Behance video modules when ordinary webpage access fails."""
        helper = Path(__file__).resolve().parent / 'behance_helper.py'
        if not helper.is_file() or not (helper.parent / 'vendor' / 'gallery_dl').is_dir():
            raise ValueError('Behance 专用解析组件不完整，请重新安装本版本。')
        cmd = [sys.executable, str(helper), '--config-ignore', '--no-colors', '--get-urls',
               '-o', 'extractor.behance.modules=video,embed', '-o', 'extractor.retries=2',
               '-o', 'extractor.timeout=20']
        if options.get('proxy'):
            cmd += ['--proxy', options['proxy']]
        if options.get('cookies'):
            cmd += ['--cookies', options['cookies']]
        cmd += ['--', project_url]
        process = self._spawn(jid, cmd)
        urls, seen, errors = [], set(), []
        try:
            for raw in process.stdout:
                self._cancelled(jid)
                line = raw.strip()
                if line.startswith('ytdl:'):
                    line = line[5:]
                if line.startswith(('http://', 'https://')):
                    line = html.unescape(line)
                    parsed = urllib.parse.urlsplit(line)
                    host = (parsed.hostname or '').lower()
                    approved = ('behance.net', 'adobe.com', 'adobestreaming.com', 'akamaized.net',
                                'cloudfront.net', 'vimeo.com', 'vimeocdn.com', 'youtube.com',
                                'youtube-nocookie.com', 'youtu.be', 'googlevideo.com')
                    if (parsed.scheme == 'https' and not parsed.username and not parsed.password
                            and any(host == d or host.endswith('.' + d) for d in approved) and line not in seen):
                        seen.add(line)
                        urls.append(line)
                elif line:
                    self._log(jid, line)
                    errors.append(line)
            code = process.wait()
        finally:
            if process.poll() is None:
                self._kill(process)
                process.wait(timeout=15)
            process.stdout.close()
        self._cancelled(jid)
        if not urls:
            detail = ' '.join(errors[-3:])[-600:]
            raise ValueError('Behance 专用解析器未找到可下载的视频' + ('：' + detail if detail else '。'))
        if code:
            self._log(jid, '部分内容解析失败，将继续下载已识别的视频。')
        return urls

    def _run_job(self, jid):
        job = self.jobs[jid]
        options = job["options"]
        if job['platform'] == 'Behance':
            try:
                urls = resolve_behance(job['url'], options)
            except (ValueError, OSError) as exc:
                self._log(jid, '常规页面解析失败，正在尝试 Behance 专用解析：' + str(exc))
                self._cancelled(jid)
                urls = self._gallery_resolve(jid, job['url'], options)
            else:
                if urls == [job['url']]:
                    try:
                        urls = self._gallery_resolve(jid, job['url'], options)
                    except (ValueError, OSError) as exc:
                        self._log(jid, str(exc) + ' 继续尝试通用解析。')
        else:
            urls = [job['url']]
        self._cancelled(jid)
        self._patch(jid, items=len(urls), item=0)
        failures, total_files = [], []
        for index, url in enumerate(urls):
            self._cancelled(jid)
            self._patch(jid, item=index + 1, state="downloading", progress=0)
            profile_dir(options, job["platform"]).mkdir(parents=True, exist_ok=True)
            command = command_for(self.engine, url, options, job["platform"],
                                  job["url"] if job["platform"] == "Behance" else None)
            if job['platform'] == 'Behance':
                command[command.index('--output') + 1] = behance_output_template(options, job['url'], url, index + 1)
            process = self._spawn(jid, command)
            current_files, output = [], []
            assert process.stdout is not None
            try:
                for line in process.stdout:
                    line = line.strip()
                    self._cancelled(jid)
                    if line.startswith("FD_PROGRESS:"):
                        try:
                            progress = json.loads(line[len("FD_PROGRESS:"):])
                            size = progress.get("total_bytes") or progress.get("total_bytes_estimate") or 0
                            done = progress.get("downloaded_bytes") or 0
                            percent = done * 100 / size if size else 0
                            speed = progress.get("speed") or 0
                            eta = progress.get("eta")
                            self._patch(jid, progress=min(99.9, percent), speed=(f"{speed / 1048576:.1f} MB/s" if speed else ""),
                                        eta=(str(int(eta)) + "s" if isinstance(eta, (int, float)) else ""))
                        except (ValueError, TypeError):
                            pass
                    elif line.startswith("FD_TITLE:"):
                        try:
                            title = str(json.loads(line[len("FD_TITLE:"):]))[:500]
                            if job['platform'] == 'Behance' and (len(urls) > 1 or title.lower().strip() in {'master', 'index', 'playlist', 'video'}):
                                title = behance_display_title(job['url'], len(urls))
                            self._patch(jid, title=title)
                        except ValueError:
                            pass
                    elif line.startswith("FD_FILE:"):
                        try:
                            path = str(Path(json.loads(line[len("FD_FILE:"):])).resolve())
                            if Path(path).is_file() and path not in current_files:
                                current_files.append(path)
                        except (ValueError, TypeError):
                            pass
                    else:
                        if line:
                            self._log(jid, line)
                            output.append(line)
                            output = output[-160:]
                        if any(s in line for s in ("[Merger]", "[VideoRemuxer]", "[ExtractAudio]", "[VideoConvertor]")):
                            self._patch(jid, state="processing", speed="", eta="")
                code = process.wait()
            finally:
                if process.poll() is None:
                    self._kill(process)
                    process.wait(timeout=15)
                process.stdout.close()
            self._cancelled(jid)
            if code:
                failures.append(human_error("\n".join(output), job["platform"]))
            if options["mode"] == "mp4":
                for path in current_files:
                    self._ensure_compatible(jid, path)
            total_files += [f for f in current_files if f not in total_files]
            self._patch(jid, files=total_files)
            if not current_files and not code:
                failures.append("未生成视频文件，可能没有可用视频源。请打开详情查看日志。")
        if failures:
            prefix = f"已保存 {len(total_files)} 个文件；其余失败：" if total_files else ""
            self._patch(jid, state="failed", error=prefix + "；".join(failures)[:900], speed="", eta="")
        else:
            self._patch(jid, state="completed", progress=100, speed="", eta="", error="")

    def _ensure_compatible(self, jid, path):
        """Guarantee MP4 mode is H.264/AAC, including a site's AV1-only fallback."""
        self._cancelled(jid)
        cmd = [self.engine.ffprobe(), "-v", "error", "-show_streams", "-show_format", "-of", "json", path]
        process = self._spawn(jid, cmd)
        try:
            raw, _ = process.communicate(timeout=30)
        except subprocess.TimeoutExpired:
            self._kill(process)
            process.communicate()
            raise ValueError("检查视频编码超时，请重试。")
        self._cancelled(jid)
        if process.returncode:
            raise ValueError("无法检查视频编码：" + raw[-250:])
        info = json.loads(raw)
        streams = info.get("streams", [])
        video = next((s for s in streams if s.get("codec_type") == "video"), {})
        audio = next((s for s in streams if s.get("codec_type") == "audio"), {})
        if video.get("codec_name") == "h264" and (not audio or audio.get("codec_name") == "aac"):
            return
        self._patch(jid, state="processing", speed="", eta="")
        self._log(jid, "正在转换为 H.264 / AAC，确保 MP4 可用于常见播放器及剪辑软件。")
        source = Path(path)
        temp = source.with_name(source.stem + ".fd-converting.mp4")
        cmd = [self.engine.ffmpeg(), "-hide_banner", "-nostdin", "-y", "-i", path,
            "-map", "0:v:0", "-map", "0:a:0?", "-map_metadata", "0", "-c:v", "libx264",
            "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart", "-progress", "pipe:1", "-nostats", str(temp)]
        process = self._spawn(jid, cmd)
        duration = float(info.get("format", {}).get("duration", 0))
        try:
            for line in process.stdout:
                self._cancelled(jid)
                if line.startswith("out_time_us=") and duration:
                    try:
                        self._patch(jid, progress=min(99.9, int(line.split("=", 1)[1]) / 10000 / duration))
                    except ValueError:
                        pass
                else:
                    self._log(jid, line.strip())
            if process.wait() != 0:
                raise ValueError("MP4 编码转换失败，原下载文件已保留。请查看任务日志。")
            self._cancelled(jid)
            os.replace(temp, source)
        finally:
            if process.poll() is None:
                self._kill(process)
                process.wait(timeout=15)
            process.stdout.close()
            temp.unlink(missing_ok=True)

    def stop(self):
        with self.condition:
            self.stopping = True
        self.action("pause")
