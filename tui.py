"""Full-screen terminal UI for Aparat Downloader v2.0.0.

Replaces the legacy CLI. Rendering uses ANSI escape sequences and keyboard
input is read by a small background thread, so no third-party TUI library is
needed (works on Windows, Linux and macOS).
"""

from __future__ import annotations

__version__ = "2.0.0"

import os
import queue
import shutil
import sys
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple

from core import (
    AparatClient,
    CancellationToken,
    format_duration,
    get_available_qualities,
    parse_aparat_input,
    sanitize_filename,
)

# Logical key names produced by the platform-specific readers.
KEY_ENTER = "enter"
KEY_ESC = "esc"
KEY_BACK = "backspace"
KEY_UP = "up"
KEY_DOWN = "down"
KEY_LEFT = "left"
KEY_RIGHT = "right"
KEY_PGUP = "pgup"
KEY_PGDN = "pgdn"
KEY_HOME = "home"
KEY_END = "end"
KEY_DELETE = "delete"
KEY_TAB = "tab"
KEY_CLEAR = "clear"
KEY_CTRL_C = "ctrl-c"

DEFAULT_DEST = "./Downloads"


# --------------------------------------------------------------------------- #
# Pure helpers (kept independent of the terminal for easy testing)
# --------------------------------------------------------------------------- #

def clamp(value: int, low: int, high: int) -> int:
    """Clamp ``value`` into the inclusive range [low, high]."""
    return max(low, min(high, value))


def format_bytes(count: float) -> str:
    """Format a byte count as a short human-readable string."""
    value = max(0.0, float(count))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024.0:
            return f"{value:.1f} {unit}"
        value /= 1024.0
    return f"{value:.1f} PB"


def format_eta(done: int, total: int, speed: float) -> str:
    """Estimate remaining time from bytes done, total bytes and bytes/second."""
    if total <= 0 or speed <= 0 or done <= 0:
        return "--:--"
    return format_duration((total - done) / speed)


def progress_bar(done: int, total: int, width: int = 30) -> str:
    """Render a filled/empty progress bar of exactly ``width`` characters."""
    width = max(1, width)
    if total <= 0:
        return "░" * width
    filled = int(width * clamp(done / total, 0.0, 1.0))
    return "█" * filled + "░" * (width - filled)


def build_quality_options(qualities: List[str]) -> List[str]:
    """Return the selectable quality list, with 'best' always first."""
    return ["best"] + [q for q in qualities if q and q != "best"]


def fit_line(text: Any, width: int) -> str:
    """Truncate or pad ``text`` to exactly ``width`` display columns."""
    value = str(text).replace("\t", " ").replace("\r", " ").replace("\n", " ")
    if len(value) > width:
        return value[: max(0, width - 1)] + "…"
    return value.ljust(width)


def run_operation(
    client: AparatClient,
    target: Dict[str, Any],
    videos: List[Dict[str, Any]],
    quality: str,
    action: str,
    destination: str,
    token: Optional[CancellationToken] = None,
    emit: Optional[Callable[..., None]] = None,
) -> Tuple[int, int, str]:
    """Download videos or export links.

    Progress is reported through ``emit(event_name, *args)`` so the UI stays
    responsive and testable. Returns (succeeded, failed, output_path).
    """
    report = emit or (lambda *_args: None)
    title = sanitize_filename(
        target.get("title") or target.get("id") or "aparat_export"
    )
    total = len(videos)

    if action == "export":
        os.makedirs(destination, exist_ok=True)
        output_path = os.path.join(destination, f"{title}.txt")
        report("status", f"Exporting {total} link(s)…")
        count = client.export_links_to_txt(videos, quality, output_path)
        report("status", f"Exported {count} link(s) to {output_path}")
        return count, total - count, output_path

    out_dir = (
        os.path.join(destination, title)
        if target.get("type") == "playlist"
        else destination
    )
    os.makedirs(out_dir, exist_ok=True)
    succeeded = failed = 0

    for index, video in enumerate(videos, start=1):
        if token is not None and token.is_cancelled():
            report("status", "Cancelled — stopping after the current video.")
            break

        name = sanitize_filename(video.get("title") or f"video_{index}")
        try:
            url, profile, is_fallback = client.resolve_download_link(video, quality)
        except (ValueError, TypeError) as err:
            failed += 1
            report("status", f"[{index}/{total}] {name}: {err}")
            report("video_done", index, False)
            continue

        if is_fallback:
            report("status", f"[{index}/{total}] {profile} (quality fallback)")

        output_path = os.path.join(out_dir, f"{name} - {profile}.mp4")
        report("file", index, name, 0, 0, 0.0)

        def on_progress(
            downloaded: int, size: int, speed: float, _idx: int = index, _name: str = name
        ) -> None:
            report("file", _idx, _name, downloaded, size, speed)

        try:
            ok = client.download_video(
                url,
                output_path,
                progress_callback=on_progress,
                cancel_token=token,
            )
        except Exception as err:  # one bad video must not abort the queue
            ok = False
            report("status", f"[{index}/{total}] {name}: {err}")

        if ok:
            succeeded += 1
        else:
            failed += 1
        report("video_done", index, bool(ok))

    return succeeded, failed, out_dir


# --------------------------------------------------------------------------- #
# Key reading
# --------------------------------------------------------------------------- #

def _read_keys_posix(output: "queue.Queue[str]") -> None:  # pragma: no cover
    """Blocking key reader for Linux/macOS terminals."""
    import select
    import termios
    import tty

    fd = sys.stdin.fileno()
    old_settings = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        escape_keys = {
            b"A": KEY_UP,
            b"B": KEY_DOWN,
            b"C": KEY_RIGHT,
            b"D": KEY_LEFT,
            b"5": KEY_PGUP,
            b"6": KEY_PGDN,
            b"H": KEY_HOME,
            b"F": KEY_END,
            b"3": KEY_DELETE,
        }
        while True:
            char = sys.stdin.buffer.read(1)
            if not char:
                return
            if char == b"\x03":
                output.put(KEY_CTRL_C)
            elif char in (b"\r", b"\n"):
                output.put(KEY_ENTER)
            elif char in (b"\x7f", b"\x08"):
                output.put(KEY_BACK)
            elif char == b"\t":
                output.put(KEY_TAB)
            elif char == b"\x15":
                output.put(KEY_CLEAR)
            elif char == b"\x1b":
                if select.select([sys.stdin], [], [], 0.05)[0]:
                    prefix = sys.stdin.buffer.read(1)
                    if prefix in (b"[", b"O"):
                        code = sys.stdin.buffer.read(1)
                        if code in (b"5", b"6", b"3"):
                            sys.stdin.buffer.read(1)  # trailing '~'
                        key = escape_keys.get(code)
                        if key:
                            output.put(key)
                            continue
                output.put(KEY_ESC)
            elif char[0] < 32:
                continue
            else:
                raw = char
                while True:
                    try:
                        output.put(raw.decode("utf-8"))
                        break
                    except UnicodeDecodeError:
                        more = sys.stdin.buffer.read(1)
                        if not more:
                            return
                        raw += more
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)


def _read_keys_windows(output: "queue.Queue[str]") -> None:  # pragma: no cover
    """Blocking key reader for Windows consoles."""
    import msvcrt

    extended = {
        "H": KEY_UP,
        "P": KEY_DOWN,
        "M": KEY_RIGHT,
        "K": KEY_LEFT,
        "I": KEY_PGUP,
        "G": KEY_PGDN,
        "S": KEY_DELETE,
    }
    while True:
        char = msvcrt.getwch()
        if char in ("\x00", "\xe0"):
            key = extended.get(msvcrt.getwch())
            if key:
                output.put(key)
        elif char in ("\r", "\n"):
            output.put(KEY_ENTER)
        elif char == "\b":
            output.put(KEY_BACK)
        elif char == "\t":
            output.put(KEY_TAB)
        elif char == "\x1b":
            output.put(KEY_ESC)
        elif char == "\x03":
            output.put(KEY_CTRL_C)
        elif char == "\x15":
            output.put(KEY_CLEAR)
        elif char >= " ":
            output.put(char)


def start_key_reader(output: "queue.Queue[str]") -> threading.Thread:
    """Start a daemon thread that forwards keystrokes into ``output``."""
    reader = _read_keys_windows if os.name == "nt" else _read_keys_posix
    thread = threading.Thread(target=reader, args=(output,), daemon=True)
    thread.start()
    return thread


# --------------------------------------------------------------------------- #
# Screen
# --------------------------------------------------------------------------- #

class Screen:
    """Minimal ANSI screen renderer, injectable for tests."""

    def __init__(self, stream: Any = None) -> None:
        self.stream = stream if stream is not None else sys.stdout

    def enable(self) -> None:
        """Prepare the terminal (enable VT processing on Windows)."""
        if os.name == "nt":  # pragma: no cover
            try:
                import ctypes

                kernel32 = ctypes.windll.kernel32
                handle = kernel32.GetStdHandle(-11)
                mode = ctypes.c_ulong()
                if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                    kernel32.SetConsoleMode(handle, mode.value | 0x0004)
            except Exception:
                pass
        if hasattr(self.stream, "reconfigure"):
            try:
                self.stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
        self.stream.write("\x1b[?25l")
        self.stream.flush()

    def disable(self) -> None:
        """Restore cursor visibility and text attributes."""
        self.stream.write("\x1b[0m\x1b[?25h\n")
        self.stream.flush()

    def size(self) -> Tuple[int, int]:
        """Return (columns, rows) with sane minima."""
        cols, rows = shutil.get_terminal_size((100, 30))
        return max(40, cols), max(12, rows)

    def render(self, lines: List[str]) -> None:
        """Draw ``lines`` at the top of the screen, clearing the rest."""
        cols, rows = self.size()
        chunks = ["\x1b[?25l", "\x1b[H"]
        for index, line in enumerate(lines[:rows], start=1):
            chunks.append(f"\x1b[{index};1H\x1b[K{fit_line(line, cols)}")
        for index in range(len(lines[:rows]) + 1, rows + 1):
            chunks.append(f"\x1b[{index};1H\x1b[K")
        chunks.append("\x1b[0m")
        self.stream.write("".join(chunks))
        self.stream.flush()


# --------------------------------------------------------------------------- #
# Application
# --------------------------------------------------------------------------- #

class TUIApp:
    """Stateful full-screen UI driven by events from worker threads."""

    S_INPUT = "input"
    S_LOADING = "loading"
    S_SELECT = "select"
    S_PROGRESS = "progress"
    S_DONE = "done"

    def __init__(
        self,
        client: Optional[AparatClient] = None,
        screen: Optional[Screen] = None,
        keys: Optional["queue.Queue[str]"] = None,
        initial_input: str = "",
    ) -> None:
        self.client = client if client is not None else AparatClient()
        self.screen = screen if screen is not None else Screen()
        self.keys = keys if keys is not None else queue.Queue()
        self.events: "queue.Queue[Tuple[Any, ...]]" = queue.Queue()

        self.state = self.S_INPUT
        self.quit = False
        self.input_value = initial_input
        self.message = ""
        self.status = ""
        self.target: Dict[str, Any] = {}
        self.videos: List[Dict[str, Any]] = []
        self.quality_options: List[str] = ["best"]
        self.quality_index = 0
        self.action = "download"
        self.dest = DEFAULT_DEST
        self.editing_dest = False
        self.scroll = 0
        self.fetch_progress = (0, 0)

        self.token: Optional[CancellationToken] = None
        self.current_index = 0
        self.current_title = ""
        self.file_done = 0
        self.file_total = 0
        self.file_speed = 0.0
        self.videos_done = 0
        self.success = 0
        self.failed = 0
        self.result_path = ""

    # -- event loop ------------------------------------------------------- #

    def run(self) -> int:
        """Run the UI until the user quits."""
        self.screen.enable()
        start_key_reader(self.keys)
        try:
            while not self.quit:
                try:
                    key = self.keys.get(timeout=0.1)
                except queue.Empty:
                    key = None
                while key is not None:
                    self.handle_key(key)
                    if self.quit:
                        break
                    try:
                        key = self.keys.get_nowait()
                    except queue.Empty:
                        key = None
                self.tick()
                self.render()
        finally:
            self.screen.disable()
        return 0

    def tick(self) -> None:
        """Apply all pending worker events (called from the UI thread)."""
        for _ in range(500):
            try:
                event = self.events.get_nowait()
            except queue.Empty:
                return
            self._apply_event(event)

    def _apply_event(self, event: Tuple[Any, ...]) -> None:
        kind = event[0]
        if kind == "fetch_progress":
            self.fetch_progress = (event[1], event[2])
        elif kind == "fetched":
            self.target = event[1]
            self.videos = self.target.get("videos", [])
            self.quality_options = build_quality_options(
                get_available_qualities(self.videos)
            )
            self.quality_index = 0
            self.scroll = 0
            self.message = ""
            self.state = self.S_SELECT
        elif kind == "status":
            self.status = str(event[1])
        elif kind == "file":
            self.current_index = event[1]
            self.current_title = event[2]
            self.file_done = event[3]
            self.file_total = event[4]
            self.file_speed = event[5]
        elif kind == "video_done":
            self.videos_done += 1
            if event[2]:
                self.success += 1
            else:
                self.failed += 1
        elif kind == "operation_done":
            result = event[1]
            self.success = result.get("success", self.success)
            self.failed = result.get("failed", self.failed)
            self.result_path = result.get("path", "")
            self.state = self.S_DONE
        elif kind == "error":
            self.message = str(event[1])
            self.status = self.message
            if self.state == self.S_LOADING:
                self.state = self.S_INPUT

    # -- workers ---------------------------------------------------------- #

    def _start_fetch(self, text: str) -> None:
        self.input_value = text
        self.message = ""
        self.status = ""
        self.fetch_progress = (0, 0)
        self.state = self.S_LOADING

        def worker() -> None:
            try:
                target_type, identifier = parse_aparat_input(text.strip())
                target = self.client.fetch_target(identifier, target_type)
                videos = target.get("videos", [])
                if not videos:
                    raise ValueError("No videos found for this playlist or video.")
                self.client.fetch_all_video_qualities(
                    videos,
                    progress_cb=lambda done, total: self.events.put(
                        ("fetch_progress", done, total)
                    ),
                )
                self.events.put(("fetched", target))
            except Exception as err:
                self.events.put(("error", str(err)))

        threading.Thread(target=worker, daemon=True).start()

    def _start_operation(self) -> None:
        if not self.videos:
            self.message = "Nothing to download: the video list is empty."
            return
        token = CancellationToken()
        self.token = token
        self.current_index = 0
        self.current_title = ""
        self.file_done = 0
        self.file_total = 0
        self.file_speed = 0.0
        self.videos_done = 0
        self.success = 0
        self.failed = 0
        self.status = "Starting…"
        self.state = self.S_PROGRESS

        quality = self.quality_options[self.quality_index]
        videos = self.videos
        target = self.target
        action, dest = self.action, self.dest

        def worker() -> None:
            try:
                ok, failed, path = run_operation(
                    self.client, target, videos, quality, action, dest, token,
                    self.events.put,
                )
                self.events.put(
                    ("operation_done", {"success": ok, "failed": failed, "path": path})
                )
            except Exception as err:
                self.events.put(("status", f"Error: {err}"))
                self.events.put(
                    (
                        "operation_done",
                        {"success": 0, "failed": len(videos), "path": dest},
                    )
                )

        threading.Thread(target=worker, daemon=True).start()

    # -- keyboard --------------------------------------------------------- #

    def handle_key(self, key: str) -> bool:
        """Handle one logical key; return False when the app should exit."""
        if key == KEY_CTRL_C:
            self.quit = True
            return False
        if self.state == self.S_INPUT:
            return self._key_input(key)
        if self.state == self.S_LOADING:
            return self._key_loading(key)
        if self.state == self.S_SELECT:
            return self._key_select(key)
        if self.state == self.S_PROGRESS:
            return self._key_progress(key)
        if self.state == self.S_DONE:
            return self._key_done(key)
        return True

    def _key_input(self, key: str) -> bool:
        if key == KEY_ESC:  # Q is a valid character in a URL/hash
            self.quit = True
            return False
        if key == KEY_ENTER:
            if self.input_value.strip():
                self._start_fetch(self.input_value)
            else:
                self.message = "Enter a playlist ID, video hash or Aparat URL."
        elif key == KEY_BACK:
            self.input_value = self.input_value[:-1]
        elif key == KEY_CLEAR:
            self.input_value = ""
        elif len(key) == 1 and key.isprintable():
            self.input_value += key
        return True

    def _key_loading(self, key: str) -> bool:
        if key == KEY_ESC or key.lower() == "q":
            self.quit = True
            return False
        return True

    def _key_select(self, key: str) -> bool:
        if self.editing_dest:
            if key in (KEY_ESC, KEY_ENTER):
                self.editing_dest = False
            elif key == KEY_BACK:
                self.dest = self.dest[:-1]
            elif key == KEY_CLEAR:
                self.dest = ""
            elif len(key) == 1 and key.isprintable():
                self.dest += key
            return True

        if key == KEY_ESC or key.lower() == "q":
            self.quit = True
            return False

        if key.lower() == "b":
            self.state = self.S_INPUT
            self.message = ""
        elif key == KEY_UP:
            self.scroll = max(0, self.scroll - 1)
        elif key == KEY_DOWN:
            self.scroll += 1
        elif key == KEY_PGUP:
            self.scroll = max(0, self.scroll - 8)
        elif key == KEY_PGDN:
            self.scroll += 8
        elif key == KEY_HOME:
            self.scroll = 0
        elif key == KEY_END:
            self.scroll = max(0, len(self.videos) - 1)
        elif key == KEY_LEFT:
            self.quality_index = clamp(
                self.quality_index - 1, 0, len(self.quality_options) - 1
            )
        elif key == KEY_RIGHT:
            self.quality_index = clamp(
                self.quality_index + 1, 0, len(self.quality_options) - 1
            )
        elif key.lower() == "a":
            self.action = "export" if self.action == "download" else "download"
        elif key.lower() == "d":
            self.editing_dest = True
        elif key == KEY_ENTER:
            self._start_operation()
        return True

    def _key_progress(self, key: str) -> bool:
        if key in (KEY_ESC,) or key.lower() == "q":
            if self.token is not None:
                self.token.cancel()
            self.quit = True
            return False
        if key.lower() == "c" and self.token is not None:
            self.token.cancel()
            self.status = "Cancelling…"
        return True

    def _key_done(self, key: str) -> bool:
        if key in (KEY_ESC,) or key.lower() == "q":
            self.quit = True
            return False
        if key.lower() == "b":
            self.state = self.S_INPUT
            self.input_value = ""
        elif key == KEY_ENTER:
            self.state = self.S_SELECT
        return True

    # -- rendering -------------------------------------------------------- #

    def render(self) -> None:
        """Compose and draw the current screen."""
        cols, rows = self.screen.size()
        right = f"v{__version__}  ·  Esc quit"
        header = f"  aparat · TUI  [{self.state.upper()}]".ljust(
            max(0, cols - len(right) - 2)
        ) + "  " + right
        body_top = 2
        body_height = max(1, rows - 4)

        if self.state == self.S_INPUT:
            body = self._render_input(cols, body_height)
        elif self.state == self.S_LOADING:
            body = self._render_loading(cols, body_height)
        elif self.state == self.S_SELECT:
            body = self._render_select(cols, body_height)
        elif self.state == self.S_PROGRESS:
            body = self._render_progress(cols, body_height)
        else:
            body = self._render_done(cols, body_height)

        lines = [fit_line(header, cols), "─" * cols]
        lines.extend(body[:body_height])
        while len(lines) < rows - 2:
            lines.append(" " * cols)
        lines.append("─" * cols)
        lines.append(fit_line(self._footer(), cols))
        self.screen.render(lines)

    def _footer(self) -> str:
        if self.state == self.S_INPUT:
            return "  Type a link/ID · Enter fetch · Esc quit"
        if self.state == self.S_LOADING:
            return "  Resolving video qualities… · Q quit"
        if self.state == self.S_SELECT:
            return "  ↑/↓ videos · ←/→ quality · A action · D folder · Enter start · B back · Esc quit"
        if self.state == self.S_PROGRESS:
            return "  Downloading… · C cancel · Q quit"
        return "  Enter back to results · B new search · Q quit"

    def _render_input(self, cols: int, height: int) -> List[str]:
        field = f"[ {self.input_value}▌ ]"
        return [
            "",
            "  Aparat Playlist & Video Downloader",
            "",
            "  Enter a playlist ID, video hash or Aparat URL:",
            "",
            "  " + field,
            "",
            "  Examples: 11402450 · nbl9l8o · https://www.aparat.com/playlist/11402450",
            "",
            ("  " + self.message) if self.message else "",
        ][:height]

    def _render_loading(self, cols: int, height: int) -> List[str]:
        done, total = self.fetch_progress
        bar = progress_bar(done, total, min(40, cols - 10))
        label = f"{done}/{total}" if total else "…"
        return [
            "",
            "  Fetching playlist metadata…",
            "",
            f"  [{bar}] {label}",
            "",
            "  Resolving qualities in parallel — please wait.",
        ][:height]

    def _render_select(self, cols: int, height: int) -> List[str]:
        target = self.target
        title = target.get("title") or "Untitled"
        channel = target.get("channel_name") or "Unknown"
        kind = "Single video" if target.get("type") == "video" else "Playlist"

        reserved = 11
        visible = max(1, height - reserved)
        self.scroll = clamp(self.scroll, 0, max(0, len(self.videos) - visible))
        end = min(len(self.videos), self.scroll + visible)

        lines: List[str] = [
            f"  Title   : {title}",
            f"  Channel : {channel}",
            f"  Type    : {kind} ({len(self.videos)} video(s))",
            "",
            "   #    TIME    QUALITIES        TITLE",
        ]
        for index in range(self.scroll, end):
            video = self.videos[index]
            profiles = ", ".join(
                sorted(
                    (
                        q.get("profile", "")
                        for q in video.get("qualities", [])
                        if q.get("profile")
                    ),
                    key=lambda p: int("".join(c for c in p if c.isdigit()) or 0),
                )
            ) or "-"
            lines.append(
                f"  {index + 1:>3}  {video.get('duration_formatted', '--:--'):<7}  "
                f"{profiles:<15.15}  {video.get('title', 'untitled')}"
            )
        if not self.videos:
            lines.append("  (no videos)")

        lines.extend(["", "  Quality :"])
        first = clamp(self.quality_index - 2, 0, max(0, len(self.quality_options) - 4))
        for index in range(first, min(len(self.quality_options), first + 4)):
            marker = "▶" if index == self.quality_index else " "
            label = (
                f"{self.quality_options[index]} — best available"
                if index == 0
                else self.quality_options[index]
            )
            lines.append(f"    {marker} [{index}] {label}")

        action_label = "Download videos" if self.action == "download" else "Export .txt links"
        lines.append(f"  Action  : {action_label}  (A to toggle)")
        cursor = "▌" if self.editing_dest else ""
        lines.append(f"  Folder  : [ {self.dest}{cursor} ]  (D to edit)")
        lines.append("  Enter   : Start operation")
        return lines

    def _render_progress(self, cols: int, height: int) -> List[str]:
        width = min(48, max(10, cols - 16))
        overall = progress_bar(self.videos_done, len(self.videos), width)
        file_bar = progress_bar(self.file_done, self.file_total, width)
        percent = (
            f"{min(100, self.file_done / self.file_total * 100):.1f}%"
            if self.file_total > 0
            else "--.-%"
        )
        return [
            "",
            "  Operation in progress",
            "",
            f"  Videos : {overall}  {self.videos_done}/{len(self.videos)}",
            f"  File   : {self.current_index}/{len(self.videos)} {self.current_title}",
            f"  [{file_bar}] {percent}",
            f"  Bytes  : {format_bytes(self.file_done)} / {format_bytes(self.file_total)}"
            f"  ·  {format_bytes(self.file_speed)}/s"
            f"  ·  ETA {format_eta(self.file_done, self.file_total, self.file_speed)}",
            "",
            f"  Status : {self.status}",
            "",
            "  Press C to cancel",
        ][:height]

    def _render_done(self, cols: int, height: int) -> List[str]:
        state = "Cancelled" if self.failed and self.success == 0 else "Finished"
        return [
            "",
            f"  {state}",
            "",
            f"  Succeeded : {self.success}",
            f"  Failed    : {self.failed}",
            f"  Output    : {self.result_path}",
            "",
            "  Enter : back to results   B : new search   Q : quit",
        ][:height]


def main() -> int:
    """Entry point for the ``aparat-tui`` command."""
    return TUIApp().run()


if __name__ == "__main__":
    sys.exit(main())
