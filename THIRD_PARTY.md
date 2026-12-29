# Third-party components

FrameDock's source code is provided in this package under the MIT License (see LICENSE).
The first-run setup downloads the official Python, FFmpeg and Deno distributions. This source bundle includes the official yt-dlp 2026.12.6 Python wheel, used as a fallback when no separately installed yt-dlp executable is present. The bundled wheel contains yt-dlp license information; these other runtime binaries are not bundled.

Version 1.0.2 also bundles the source distribution of gallery-dl 1.32.19 and its Python dependencies for Behance extraction. Gallery-dl is GPL-2.0-only; licenses for gallery-dl, requests, urllib3, certifi, idna, and charset-normalizer are included in their respective vendor/*.dist-info/licenses folders. Source: https://github.com/mikf/gallery-dl

| Component | Source | License / notes |
|---|---|---|
| Python portable runtime | https://www.python.org/downloads/windows/ | Python Software Foundation License; license files retained from the runtime archive |
| yt-dlp | https://github.com/yt-dlp/yt-dlp | Source: Unlicense; official PyInstaller executables include GPLv3+ dependencies. See upstream LICENSE and THIRD_PARTY_LICENSES.txt |
| Deno | https://github.com/denoland/deno | MIT; includes third-party notices, see upstream source |
| FFmpeg Windows essentials build | https://www.gyan.dev/ffmpeg/builds/ | This distributor's static build is GPLv3; see upstream build/source links and the license retained with the tool |

Support and format selection follow yt-dlp's current documentation:
https://github.com/yt-dlp/yt-dlp
https://github.com/yt-dlp/yt-dlp/wiki/EJS

Behance's embed types are documented at:
https://help.behance.net/hc/en-us/articles/204484594-Guide-Embedding-Media

The interface uses Radix Colors, MIT licensed; see web/RADIX_COLORS_LICENSE.txt. Source: https://github.com/radix-ui/colors

The UI uses no remote fonts, analytics, or externally hosted scripts.
