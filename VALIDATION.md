# FrameDock 1.0.10 验证记录

## Instagram 功能验证

Instagram 视频帖子与 Reels 链接识别、移动端链接转换、批量队列、重复链接、代理与 Cookies 参数传递的自动化测试通过。Linux 测试环境全部 54 项 Python 测试通过，前端 JavaScript 语法检查通过。未进行 Instagram 真实在线下载、分享短链跳转和 Windows 安装实测；平台登录、网络和接口变化可能影响实际下载。

## 1.0.9 随包 yt-dlp 验证

已随包加入官方 yt-dlp 2026.12.6 Python wheel，使用随包组件运行版本检查，并从本机 HTTP 服务成功下载测试视频。Linux 环境下 52 项自动化测试通过。尚未在 Windows 实机测试启动、安装及真实平台下载。

## 2026-12-11 补充验证

在 Linux 测试环境安装 yt-dlp 2026.12.6 后，使用 Python 运行全部 51 项自动化测试，结果全部通过。包括本地测试视频的下载、合并与转码验证；这不等同于 Windows 实机安装或 Facebook 等平台真实网络下载验证。

验证日期：2026-11-04（北京时间）。本次构建环境为 Linux，不是用户的 Windows 电脑。

## 已实际执行

- 1.0.8 新增 Facebook 视频、Reels 和分享链接、哔哩哔哩视频和 b23.tv 分享链接识别，保留链接查询参数；51 项 Python 测试通过；本地模拟下载队列和界面验证混合批量、保存路径、分 P 参数以及既有代理和 Cookies 参数。Facebook、哔哩哔哩真实在线下载和 Windows 安装仍未实测。

- 1.0.7 修复 Behance 多视频和跨作品同名媒体路径碰撞，输出分作品目录和序号；任务含多个视频源时打开目录。使用真实 yt-dlp 从本机 HTTP 下载三条不同颜色、同名 master.m3u8 测试视频，验证三个文件内容不同；使用 DOM 测试验证多文件打开目录、单文件打开视频。历史记录和既有文件不自动更改。在线 Behance 页面及 Windows 安装启动仍需实际验证。

- 1.0.6 使用独立 Chrome 配置启动工作台。用户在其 Windows 电脑手动测试相同的 Chrome 启动参数并确认工作台打开；本次打包后的桌面快捷方式尚未在 Windows 实机验证。

- 1.0.5 改进启动提示、并发启动互斥、Chrome 回退、修复快捷方式和诊断入口；进行了脚本语法检查和本地自动化测试，45 项测试通过。Windows 桌面快捷方式、PowerShell 运行与浏览器唤起没有实机验证。

- 1.0.4 新增 Pinterest 链接和 pin.it 短链接识别；44 项 Python 测试通过，覆盖混合队列、输出目录、链接识别与错误提示；尚未在线下载 Pinterest 视频。
- 本次前端 JavaScript 语法检查通过；本次环境缺少 jsdom，以下 DOM 交互测试为旧版验证记录。

- 1.0.3 修改 Windows 启动流程：先校验本地服务，再优先调用 Chrome 打开工作台；已进行脚本语法检查。本构建环境不是 Windows，未执行 Windows 启动实测。
- 1.0.2 在本地验证：常规 Behance 页面请求被拒绝时，切换到随包解析器并将识别结果交给原下载队列；使用真实随包解析器和样例视频模块验证原生视频地址提取；验证代理参数转发与候选视频域名过滤。具体 Behance 页面线上访问仍未验证。
- 旧版 37 项 Python 测试通过，覆盖原有 24 项下载/队列/API 测试，以及新增的 13 项组件配置测试。
- 新增测试模拟 SSL `UNEXPECTED_EOF_WHILE_READING` 和连接提前中断，验证会切换传输通道、清理半成品并保留旧组件；验证 GitHub API 失败时读取官方发布校验文件、分组件保留安装结果、本地 exe/ZIP 导入、错误哈希拒绝替换、取消配置、HTTPS 限制与 Windows x64 文件结构检查。Windows 下载通道调用在 Linux 上使用替身验证，未将其当作 Windows 原生联网实测。
- 使用真实 yt-dlp 从本机 HTTP 服务下载**自行生成的测试视频**，执行 FFmpeg 兼容性转换，再以 ffprobe 确认输出包含 H.264 视频与 AAC 音频。
- 使用 jsdom 驱动实际前端 JavaScript，对接本机测试 API，完成批量加入、重复链接跳过、全部继续与暂停、搜索、详情弹窗、MP3 格式切换、偏好保存、本地导入入口和页面导航验证；未发现 JavaScript 运行错误。这属于 DOM / API 交互测试，不等同于浏览器截图级视觉检查。
- Python 源码编译检查通过，JavaScript 语法检查通过，PowerShell 脚本的 tree-sitter 语法解析通过。
- Windows x64 GUI 启动器已通过 Zig 交叉编译；PE 文件类型与 Windows GUI 子系统已检查。

## 尚未实际验证

- Windows 10/11 上的桌面快捷方式创建、复制安装、版本升级交接、Windows curl/PowerShell 的真实联网配置、Python 可执行文件签名校验和系统文件夹/文件对话框。
- YouTube、Vimeo、Behance、Pinterest、Facebook、哔哩哔哩的真实在线链接下载，以及当前网站的登录、地域、限流或验证要求。本环境对外部站点的网络访问受限，未将这些项目标记为实测通过。
- Windows 浏览器中的最终视觉排版；当前运行环境无法建立可用于截图审查的本地浏览器连接。

Behance 解析已用具有 Vimeo、YouTube、原生视频和 JSON 转义 iframe 的页面样例测试，尚未获得真实作品页的在线兼容性验证。平台或网页结构变化时可能需要更新解析逻辑。

本包是完整可运行实现与 Windows 启动包，以上未实测项目仍可能出现环境相关问题。遇到失败可从工作台“详情”或 `%LOCALAPPDATA%\FrameDock\error.log` 获取具体信息。
