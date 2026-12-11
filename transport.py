"""Verified HTTPS with Windows-native transports and bounded fallback/retry."""
from __future__ import annotations
import os
import http.client
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request


class DownloadError(OSError):
    pass


class DownloadCancelled(Exception):
    pass


class Downloader:
    def __init__(self, proxy="", report=None, windows=None, allow_http=False, cancel=None):
        self.proxy = proxy
        self.report = report or (lambda **_: None)
        self.windows = os.name == "nt" if windows is None else windows
        self.allow_http = allow_http
        self.last_method = ""
        self.cancel = cancel

    def _check_cancel(self):
        if self.cancel is not None and self.cancel.is_set():
            raise DownloadCancelled("已停止组件配置。")

    def _methods(self):
        methods = []
        if self.windows:
            system = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
            curl = system / "curl.exe"
            powershell = system / "WindowsPowerShell" / "v1.0" / "powershell.exe"
            if curl.is_file():
                methods.append(("Windows 系统 curl", lambda u, p, m, l: self._curl(str(curl), u, p, m, l)))
            if powershell.is_file() and not self.proxy.startswith("socks"):
                methods.append(("Windows 系统 HTTPS", lambda u, p, m, l: self._powershell(str(powershell), u, p, m, l)))
        if not self.proxy.startswith("socks"):
            methods.append(("Python HTTPS", self._urllib))
        return methods

    def _validate_url(self, url):
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme not in ({"https", "http"} if self.allow_http else {"https"}) or not parsed.hostname:
            raise ValueError("组件只能从 HTTPS 地址下载。")
        if parsed.username or parsed.password:
            raise ValueError("组件地址不应包含账号密码。")

    def get(self, url, limit=6_000_000):
        with tempfile.TemporaryDirectory(prefix="framedock-manifest-") as folder:
            target = Path(folder) / "manifest"
            self.download(url, target, "读取官方组件清单", maximum=limit)
            return target.read_bytes()

    def download(self, url, target, label, maximum=600_000_000):
        self._check_cancel()
        self._validate_url(url)
        target = Path(target)
        part = target.with_name(target.name + ".transfer")
        methods = self._methods()
        if not methods:
            raise DownloadError("找不到支持当前代理的系统下载通道；可填写 HTTP 代理地址或导入本地组件。")
        failures = []
        try:
            for attempt in range(2):
                for name, transfer in methods:
                    self._check_cancel()
                    part.unlink(missing_ok=True)
                    self.last_method = name
                    self.report(message=f"{label} · {name}" + (" · 重试" if attempt else ""), progress=0)
                    try:
                        transfer(url, part, maximum, label)
                        if not part.is_file() or part.stat().st_size == 0:
                            raise DownloadError("下载结果为空。")
                        if part.stat().st_size > maximum:
                            raise DownloadError("组件文件超出预期大小。")
                        os.replace(part, target)
                        return
                    except (OSError, ValueError, subprocess.SubprocessError, http.client.HTTPException) as exc:
                        # Keep credentials out of error messages; retain the host and method.
                        reason = str(exc)
                        if self.proxy:
                            reason = reason.replace(self.proxy, "[代理]")
                        failures.append(f"{name}: {reason[-360:]}")
                if attempt == 0:
                    time.sleep(0.3)
            host = urllib.parse.urlsplit(url).hostname
            raise DownloadError(f"连接 {host} 失败；" + "；".join(failures[-len(methods):]))
        finally:
            part.unlink(missing_ok=True)

    def _effective_proxy(self):
        if self.proxy:
            return self.proxy
        proxies = urllib.request.getproxies()
        return proxies.get("https") or proxies.get("http") or proxies.get("all") or ""

    def _curl(self, executable, url, target, maximum, label):
        # -q disables user curlrc files; certificate and host verification remain enabled.
        protocol = "=http,https" if self.allow_http else "=https"
        maximum_time = "45" if maximum <= 6_000_000 else "1200"
        command = [executable, "-q", "--fail", "--location", "--silent", "--show-error", "--http1.1",
            "--proto", protocol, "--proto-redir", protocol, "--tlsv1.2", "--connect-timeout", "15",
            "--max-time", maximum_time, "--speed-limit", "1024", "--speed-time", "25",
            "--max-filesize", str(maximum), "--user-agent", "FrameDock/1.0.1", "--output", str(target)]
        proxy = self._effective_proxy()
        if proxy:
            command += ["--proxy", proxy]
            if self.proxy:
                command += ["--noproxy", ""]
        command += [url]
        self._external(command, target, maximum, label)

    def _powershell(self, executable, url, target, maximum, label):
        command = [executable, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
            str(Path(__file__).with_name("download_file.ps1")), "-Url", url, "-Destination", str(target),
            "-MaximumBytes", str(maximum)]
        if self.proxy:
            command += ["-Proxy", self.proxy]
        self._external(command, target, maximum, label)

    def _external(self, command, target, maximum, label):
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL, creationflags=flags)
        deadline = time.monotonic() + (60 if maximum <= 6_000_000 else 1230)
        try:
            while process.poll() is None:
                self._check_cancel()
                received = target.stat().st_size if target.exists() else 0
                if received > maximum:
                    raise DownloadError("组件文件超出预期大小。")
                if time.monotonic() > deadline:
                    raise DownloadError("系统下载通道超时。")
                self.report(message=f"{label} · {self.last_method} · {received / 1048576:.1f} MB", progress=0)
                time.sleep(0.25)
            stdout, stderr = process.communicate()
            if process.returncode:
                reason = (stderr or stdout).decode("utf-8", "replace").strip()
                raise DownloadError(reason[-800:] or f"系统下载器退出码 {process.returncode}")
        finally:
            if process.poll() is None:
                process.kill()
            process.communicate()

    def _urllib(self, url, target, maximum, label):
        validate = self._validate_url
        class CheckedRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                validate(newurl)
                return super().redirect_request(req, fp, code, msg, headers, newurl)
        handlers = [CheckedRedirect()]
        if self.proxy:
            handlers.append(urllib.request.ProxyHandler({"http": self.proxy, "https": self.proxy}))
        opener = urllib.request.build_opener(*handlers)
        request = urllib.request.Request(url, headers={"User-Agent": "FrameDock/1.0.1", "Connection": "close"})
        with opener.open(request, timeout=30) as response, target.open("wb") as output:
            # Avoid an HTTPS-to-HTTP redirect silently changing verification requirements.
            self._validate_url(response.geturl())
            length = int(response.headers.get("Content-Length", "0"))
            if length > maximum:
                raise DownloadError("组件文件超出预期大小。")
            received = 0
            for block in iter(lambda: response.read(256 * 1024), b""):
                self._check_cancel()
                output.write(block)
                received += len(block)
                if received > maximum:
                    raise DownloadError("组件文件超出预期大小。")
                self.report(message=f"{label} · {received / 1048576:.1f} MB" +
                    (f" / {length / 1048576:.1f} MB" if length else ""), progress=min(100, received*100/length) if length else 0)
            if length and received != length:
                raise DownloadError("连接提前中断，文件未下载完整。")
