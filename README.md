# aparat-dl

Download videos and playlists from [Aparat](https://www.aparat.com/) with a full-screen terminal UI or a PyQt5 GUI.

Fork of [alibakhtiari/aparat_playlist_downloader](https://github.com/alibakhtiari/aparat_playlist_downloader). The legacy CLI has been replaced by a dependency-free TUI.

[English](README.md) · [فارسی](README.fa.md)

## Features

- Playlist and single-video URLs/IDs, with parallel quality detection and fallback.
- Direct download or `.txt` link export for IDM / aria2.
- Full-screen keyboard-driven TUI (Windows, Linux, macOS) — no extra TUI dependency.
- Optional PyQt5 GUI with Persian RTL layout.

## Install

```bash
git clone https://github.com/SMHO179/aparat-dl.git
cd aparat-dl
pip install -r requirements.txt
pip install -e .        # optional: registers aparat-tui and aparat-gui
```

Python 3.8+ is required. TUI needs only `requests`; the GUI needs `PyQt5`.

## Usage

```bash
python tui.py           # or: aparat-tui
python gui.py           # or: aparat-gui
```

In the TUI: type an ID/hash or URL, press **Enter**, pick quality with **←/→**, toggle action with **A**, edit the output folder with **D**, then press **Enter** to start. **↑/↓** scroll the video list, **C** cancels a download, **B** goes back, **Esc** quits.

## Python API

```python
from core import AparatClient, parse_aparat_input

client = AparatClient()
kind, ident = parse_aparat_input("11402450")
target = client.fetch_target(ident, kind)
client.fetch_all_video_qualities(target["videos"])
client.export_links_to_txt(target["videos"], "720", "links.txt")
```

## Tests

```bash
python -m unittest discover -s tests -v
```

## License

MIT © Ali Bakhtiari; fork maintained by [SMHO179](https://github.com/SMHO179).
