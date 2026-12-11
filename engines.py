"""Portable tools: verified downloads, incremental install, and local import."""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import zipfile

from transport import Downloader, DownloadError, DownloadCancelled

NAMES = ("yt-dlp", "ffmpeg", "ffprobe", "deno")


class Engines:
    def __init__(self, data_dir, system=False):
        self.root = Path(data_dir) / "tools"
        self.root.mkdir(parents=True, exist_ok=True)
        self.system = system
        self.lock = threading.RLock()
        self.cancel_event = threading.Event()
        self.worker = None
        self.state = {"busy": False, "message": "准备检查下载组件", "progress": 0, "error": "", "warning": ""}
        if self.ready():
            self.state["message"] = "基础下载组件已就绪"

    def _path(self, name):
        path = self.root / (name + (".exe" if os.name == "nt" else ""))
        if path.is_file():
            return str(path)
        return shutil.which(name) if self.system else None

    def _bundled_ytdlp(self):
        wheel = Path(__file__).resolve().parent / 'vendor' / 'yt_dlp-2026.12.6-py3-none-any.whl'
        return wheel if wheel.is_file() else None

    def command(self):
        path = self._path("yt-dlp")
        if path:
            return [path]
        if self._bundled_ytdlp():
            return [sys.executable, str(Path(__file__).resolve().parent / 'bundled_ytdlp.py')]
        if self.system:
            return [sys.executable, "-m", "yt_dlp"]
        raise ValueError("下载组件未安装，请配置或导入下载组件。")

    def ffmpeg(self): return self._path("ffmpeg") or ""
    def ffprobe(self): return self._path("ffprobe") or ""
    def deno(self): return self._path("deno")

    def ready(self):
        if getattr(self, "state", {}).get("busy"):
            return False
        has_ytdlp = bool(self._path("yt-dlp") or self._bundled_ytdlp())
        if not has_ytdlp and self.system:
            try:
                import importlib.util
                has_ytdlp = bool(importlib.util.find_spec("yt_dlp"))
            except ImportError:
                pass
        return bool(has_ytdlp and self.ffmpeg() and self.ffprobe())

    def status(self):
        with self.lock:
            result = dict(self.state)
            result["ready"] = self.ready()
            result["components"] = {name: bool(self._path(name)) for name in NAMES}
            result["components"]["yt-dlp"] |= bool(self._bundled_ytdlp())
            result["complete"] = all(result["components"].values())
            if result["ready"] and not self.deno():
                result["warning"] = "YouTube 支持组件 Deno 尚未就绪；Vimeo 等基础下载可用，部分 YouTube 视频可能受限。"
            return result

    def _update(self, **values):
        with self.lock:
            self.state.update(values)

    def install(self, update=False, proxy=""):
        with self.lock:
            if self.state["busy"]:
                return
            if os.name != "nt":
                if self.ready():
                    self._update(message="使用本机下载组件", error="")
                    return
                raise ValueError("自动组件配置面向 Windows 10/11 64 位。")
            self.state.update(busy=True, error="", warning="", message="连接官方组件下载源…", progress=0)
            self.cancel_event.clear()
        self.worker = threading.Thread(target=self._install, args=(update, proxy), daemon=True)
        self.worker.start()

    def cancel_install(self):
        self.cancel_event.set()
        if self.state["busy"]:
            self._update(message="正在停止配置，已完成的组件会保留…")

    def close(self):
        self.cancel_install()
        if self.worker and self.worker is not threading.current_thread():
            self.worker.join(timeout=2)

    @staticmethod
    def _sum_for(text, filename):
        for line in text.splitlines():
            match = re.match(r"^\s*([a-fA-F0-9]{64})\s+\*?(.+?)\s*$", line)
            if match and PurePosixPath(match[2].replace("\\", "/")).name == filename:
                return match[1].lower()
        return None

    def _release_asset(self, net, repo, name):
        api_error = None
        try:
            release = json.loads(net.get(f"https://api.github.com/repos/{repo}/releases/latest"))
            asset = next(a for a in release["assets"] if a["name"] == name)
            url = asset["browser_download_url"]
            if not url.startswith(f"https://github.com/{repo}/releases/download/"):
                raise ValueError("组件来源与预期不一致。")
            digest = asset.get("digest") or ""
            expected = digest[7:] if digest.startswith("sha256:") else ""
            if re.fullmatch(r"[a-fA-F0-9]{64}", expected):
                return url, expected.lower()
            names = ["SHA2-256SUMS"] if repo == "yt-dlp/yt-dlp" else [name + ".sha256sum", "checksums.sha256"]
            for checksum_name in names:
                item = next((a for a in release["assets"] if a["name"] == checksum_name), None)
                if not item:
                    continue
                text = net.get(item["browser_download_url"]).decode("utf-8")
                expected = self._sum_for(text, name)
                if not expected and checksum_name == name + ".sha256sum":
                    parts = text.strip().split()
                    expected = parts[0] if parts and re.fullmatch(r"[a-fA-F0-9]{64}", parts[0]) else None
                if expected:
                    return url, expected.lower()
            raise ValueError("官方发布中没有可用的 SHA-256 校验值。")
        except (OSError, ValueError, KeyError, StopIteration) as exc:
            api_error = exc
        base = f"https://github.com/{repo}/releases/latest/download/"
        checksums = ["SHA2-256SUMS"] if repo == "yt-dlp/yt-dlp" else [name + ".sha256sum", "checksums.sha256"]
        for checksum_name in checksums:
            try:
                text = net.get(base + checksum_name).decode("utf-8")
                expected = self._sum_for(text, name)
                if not expected and checksum_name == name + ".sha256sum":
                    parts = text.strip().split()
                    expected = parts[0] if parts and re.fullmatch(r"[a-fA-F0-9]{64}", parts[0]) else None
                if expected:
                    return base + name, expected.lower()
            except (OSError, ValueError, IndexError):
                continue
        raise DownloadError(f"无法读取 {name} 的官方校验清单：{api_error}")

    def _download(self, net, url, path, expected, label):
        net.download(url, path, label)
        self._verify(path, expected)

    @staticmethod
    def _verify(path, expected):
        if not re.fullmatch(r"[a-fA-F0-9]{64}", expected or ""):
            raise ValueError("SHA-256 校验值无效。")
        digest = hashlib.sha256()
        with Path(path).open("rb") as file:
            for block in iter(lambda: file.read(1024*1024), b""):
                digest.update(block)
        if digest.hexdigest() != expected.lower():
            raise ValueError(Path(path).name + " 文件校验失败，请重新下载。")

    @staticmethod
    def _check_pe(path):
        with Path(path).open("rb") as file:
            header = file.read(64)
            if len(header) < 64 or header[:2] != b"MZ":
                raise ValueError(Path(path).name + " 不是有效的 Windows 程序，可能下载成了错误网页。")
            offset = struct.unpack_from("<I", header, 60)[0]
            if offset > 16_000_000:
                raise ValueError("Windows 程序头异常。")
            file.seek(offset)
            pe = file.read(6)
            if len(pe) != 6 or pe[:4] != b"PE\0\0" or struct.unpack_from("<H", pe, 4)[0] != 0x8664:
                raise ValueError(Path(path).name + " 需要是 Windows x64 版本。")

    def _check_binary(self, path):
        self._check_pe(path)
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        arg = "-version" if path.stem in {"ffmpeg", "ffprobe"} else "--version"
        completed = subprocess.run([str(path), arg], capture_output=True, timeout=45, creationflags=flags)
        output = (completed.stdout + completed.stderr).decode("utf-8", "replace").strip()
        expected = {"yt-dlp": r"^20\d\d\.\d\d\.\d\d", "ffmpeg": r"ffmpeg version", "ffprobe": r"ffprobe version", "deno": r"^deno\s+\d"}
        if completed.returncode or not re.search(expected[path.stem], output, re.I):
            raise ValueError(path.name + " 运行检查未通过，请选择官方 Windows x64 组件。")

    def _extract(self, archive, stage, names):
        files = []
        with zipfile.ZipFile(archive) as zipf:
            for name in names:
                matches = [i for i in zipf.infolist() if PurePosixPath(i.filename.replace("\\", "/")).name == name]
                if len(matches) != 1:
                    raise ValueError(Path(archive).name + " 中没有唯一的 " + name)
                item = matches[0]
                if item.file_size <= 0 or item.file_size > 500_000_000:
                    raise ValueError("组件解压大小异常。")
                target = Path(stage) / name
                with zipf.open(item) as source, target.open("wb") as output:
                    shutil.copyfileobj(source, output)
                self._check_binary(target)
                files.append(target)
            for item in zipf.infolist():
                name = PurePosixPath(item.filename.replace("\\", "/")).name
                if name.lower() in {"license", "license.txt", "readme.txt"} and item.file_size < 1_000_000:
                    prefix = "deno-" if names == ("deno.exe",) else "ffmpeg-"
                    target = Path(stage) / (prefix + name)
                    with zipf.open(item) as source, target.open("wb") as output:
                        shutil.copyfileobj(source, output)
                    files.append(target)
        return files

    def _commit(self, paths):
        for path in paths:
            os.replace(path, self.root / path.name)

    def _install_component(self, net, stage, component):
        if component == "yt-dlp":
            url, sha = self._release_asset(net, "yt-dlp/yt-dlp", "yt-dlp.exe")
            dest = stage / "yt-dlp.exe"
            self._download(net, url, dest, sha, "下载视频解析组件")
            self._check_binary(dest)
            return [dest]
        if component == "deno":
            url, sha = self._release_asset(net, "denoland/deno", "deno-x86_64-pc-windows-msvc.zip")
            archive = stage / "deno.zip"
            self._download(net, url, archive, sha, "下载 YouTube 支持组件")
            return self._extract(archive, stage, ("deno.exe",))
        archive = stage / "ffmpeg.zip"
        try:
            url = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
            checksum = net.get(url + ".sha256").decode().split()[0]
            self._download(net, url, archive, checksum, "下载音视频合并组件")
        except (OSError, ValueError, IndexError):
            self._update(message="正在切换 FFmpeg 官方构建下载源…")
            url, checksum = self._release_asset(net, "yt-dlp/FFmpeg-Builds", "ffmpeg-master-latest-win64-gpl.zip")
            self._download(net, url, archive, checksum, "下载音视频合并组件")
        return self._extract(archive, stage, ("ffmpeg.exe", "ffprobe.exe"))

    def _finish(self, errors, message):
        self._update(busy=False, progress=100, error="", warning="")
        if errors:
            self._update(error="配置未全部完成：" + "；".join(errors)[:1700] +
                "。已成功安装的组件已保留。可在下载设置填写代理的 HTTP 地址后重试，或从浏览器下载官方组件并导入。",
                message="组件配置需要继续")
        else:
            self._update(message=message)

    def _install(self, update, proxy):
        errors = []
        net = Downloader(proxy, self._update, cancel=self.cancel_event)
        for component in ("yt-dlp", "ffmpeg", "deno"):
            if self.cancel_event.is_set():
                break
            needed = not self._path(component) or (component == "ffmpeg" and not self._path("ffprobe"))
            if component == "yt-dlp" and self._bundled_ytdlp():
                needed = False
            if not update and not needed:
                continue
            try:
                with tempfile.TemporaryDirectory(prefix="setup-", dir=self.root) as folder:
                    self._commit(self._install_component(net, Path(folder), component))
            except DownloadCancelled:
                break
            except Exception as exc:
                errors.append(component + ": " + str(exc))
        self._finish(errors, "配置已停止；可修改代理后重试，或导入本地组件。" if self.cancel_event.is_set() else "下载组件已就绪")

    def import_folder(self, folder):
        source = Path(folder).expanduser()
        if not source.is_absolute() or not source.is_dir():
            raise ValueError("请选择存放官方组件文件的本地文件夹。")
        with self.lock:
            if self.state["busy"]:
                raise ValueError("正在配置组件，请等待完成后再导入。")
            self.state.update(busy=True, error="", warning="", message="检查本地组件…", progress=0)
            self.cancel_event.clear()
        self.worker = threading.Thread(target=self._import, args=(source,), daemon=True)
        self.worker.start()

    def _local_checksum(self, source):
        named = source.with_name(source.name + ".sha256")
        sumfiles = [p for p in source.parent.iterdir() if p.is_file() and
                    (p.name == "SHA2-256SUMS" or p.suffix in {".sha256", ".sha256sum"}) and p.stat().st_size < 1_000_000]
        for file in sumfiles:
            text = file.read_text("utf-8-sig", errors="replace")
            checksum = self._sum_for(text, source.name)
            if not checksum and (file == named or file.name == source.name + ".sha256sum"):
                parts = text.strip().split()
                if parts and re.fullmatch(r"[a-fA-F0-9]{64}", parts[0]):
                    checksum = parts[0]
                else:
                    raise ValueError(file.name + " 校验文件格式无效。")
            if checksum:
                self._verify(source, checksum)
                return True
        return False

    def _import(self, source):
        errors, imported = [], []
        try:
            with tempfile.TemporaryDirectory(prefix="import-", dir=self.root) as folder:
                stage = Path(folder)
                directories = [source, source / "bin"]
                directories += [p / "bin" for p in source.glob("ffmpeg*") if p.is_dir()]
                for name in NAMES:
                    if self.cancel_event.is_set():
                        break
                    candidate = next((p / (name + ".exe") for p in directories if (p / (name + ".exe")).is_file()), None)
                    if not candidate:
                        continue
                    try:
                        if candidate.stat().st_size > 500_000_000:
                            raise ValueError("组件文件过大。")
                        self._local_checksum(candidate)
                        dest = stage / candidate.name
                        shutil.copyfile(candidate, dest)
                        self._check_binary(dest)
                        self._commit([dest])
                        imported.append(name)
                    except Exception as exc:
                        errors.append(candidate.name + ": " + str(exc))
                for pattern, names in (("ffmpeg*.zip", ("ffmpeg.exe", "ffprobe.exe")),
                                       ("deno*windows-msvc*.zip", ("deno.exe",))):
                    if self.cancel_event.is_set():
                        break
                    candidates = sorted(source.glob(pattern), key=lambda p: p.stat().st_mtime, reverse=True)
                    if not candidates or all(Path(n).stem in imported for n in names):
                        continue
                    archive = candidates[0]
                    try:
                        if archive.stat().st_size > 600_000_000:
                            raise ValueError("组件压缩包过大。")
                        self._local_checksum(archive)
                        self._commit(self._extract(archive, stage, names))
                        imported += [Path(n).stem for n in names]
                    except Exception as exc:
                        errors.append(archive.name + ": " + str(exc))
            if not imported and not errors:
                errors.append("目录中未找到 yt-dlp.exe、deno.exe 或 Windows FFmpeg / Deno ZIP")
            missing = [name for name in NAMES if not self._path(name)]
            message = ("已导入：" + "、".join(imported)) if imported else "未导入组件"
            if missing:
                message += "；仍缺少：" + "、".join(missing)
            self._finish(errors, message)
        except Exception as exc:
            self._finish([str(exc)], "导入失败")
