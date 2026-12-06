"""Unit tests for the dependency-free full-screen TUI."""

import os
import queue
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import tui
from core import CancellationToken


class FakeScreen:
    """Minimal screen double recording rendered frames."""

    def __init__(self, size=(80, 24)):
        self.size_value = size
        self.frames = []
        self.enabled = False
        self.disabled = False

    def enable(self):
        self.enabled = True

    def disable(self):
        self.disabled = True

    def size(self):
        return self.size_value

    def render(self, lines):
        self.frames.append(list(lines))


class TestHelpers(unittest.TestCase):
    def test_clamp(self):
        self.assertEqual(tui.clamp(5, 0, 3), 3)
        self.assertEqual(tui.clamp(-1, 0, 3), 0)
        self.assertEqual(tui.clamp(2, 0, 3), 2)

    def test_format_bytes(self):
        self.assertEqual(tui.format_bytes(512), "512.0 B")
        self.assertEqual(tui.format_bytes(2048), "2.0 KB")
        self.assertEqual(tui.format_bytes(5 * 1024 ** 2), "5.0 MB")

    def test_progress_bar(self):
        self.assertEqual(tui.progress_bar(5, 10, 10), "█████░░░░░")
        self.assertEqual(tui.progress_bar(10, 10, 4), "████")
        self.assertEqual(tui.progress_bar(0, 0, 3), "░░░")

    def test_format_eta(self):
        self.assertEqual(tui.format_eta(0, 100, 0), "--:--")
        self.assertEqual(tui.format_eta(50, 150, 50), "00:02")
        self.assertEqual(tui.format_eta(50, 0, 50), "--:--")

    def test_fit_line(self):
        self.assertEqual(tui.fit_line("abc", 5), "abc  ")
        self.assertEqual(len(tui.fit_line("abcdefgh", 5)), 5)

    def test_build_quality_options(self):
        self.assertEqual(
            tui.build_quality_options(["720p", "360p"]), ["best", "720p", "360p"]
        )


class TestRunOperation(unittest.TestCase):
    def setUp(self):
        self.target = {
            "type": "playlist",
            "id": "11402450",
            "title": "My Playlist",
            "videos": [],
        }
        self.videos = [
            {"uid": "a", "title": "One", "qualities": []},
            {"uid": "b", "title": "Two", "qualities": []},
        ]

    def test_export(self):
        client = MagicMock()
        client.export_links_to_txt.return_value = 2
        events = []
        with tempfile.TemporaryDirectory() as tmpdir:
            ok, failed, path = tui.run_operation(
                client,
                self.target,
                self.videos,
                "720p",
                "export",
                tmpdir,
                emit=lambda *args: events.append(args),
            )
            self.assertEqual(path, os.path.join(tmpdir, "My Playlist.txt"))
        self.assertEqual((ok, failed), (2, 0))
        client.export_links_to_txt.assert_called_once()
        self.assertTrue(any(e[0] == "status" for e in events))

    def test_download_with_progress(self):
        client = MagicMock()
        client.resolve_download_link.return_value = ("https://cdn/x.mp4", "720p", False)

        def fake_download(url, path, progress_callback=None, cancel_token=None):
            progress_callback(5, 10, 1024)
            return True

        client.download_video.side_effect = fake_download
        events = []
        with tempfile.TemporaryDirectory() as tmpdir:
            ok, failed, path = tui.run_operation(
                client,
                self.target,
                self.videos,
                "720p",
                "download",
                tmpdir,
                emit=lambda *args: events.append(args),
            )
            self.assertEqual(path, os.path.join(tmpdir, "My Playlist"))
            self.assertTrue(os.path.isdir(path))
            self.assertIn("One - 720p.mp4", client.download_video.call_args_list[0][0][1])

        self.assertEqual((ok, failed), (2, 0))
        self.assertEqual(len([e for e in events if e[0] == "video_done"]), 2)
        self.assertTrue(any(e[0] == "file" and e[3] == 5 for e in events))

    def test_quality_failure_does_not_abort_queue(self):
        client = MagicMock()
        client.resolve_download_link.side_effect = [
            ValueError("no qualities"),
            ("https://cdn/b.mp4", "360p", True),
        ]
        client.download_video.return_value = True
        ok, failed, _ = tui.run_operation(
            client,
            self.target,
            self.videos,
            "720p",
            "download",
            tempfile.gettempdir(),
        )
        self.assertEqual((ok, failed), (1, 1))
        self.assertEqual(client.download_video.call_count, 1)

    def test_cancellation_stops_before_first_video(self):
        client = MagicMock()
        token = CancellationToken()
        token.cancel()
        with tempfile.TemporaryDirectory() as tmpdir:
            ok, failed, _ = tui.run_operation(
                client,
                self.target,
                self.videos,
                "best",
                "download",
                tmpdir,
                token,
            )
        self.assertEqual((ok, failed), (0, 0))
        client.download_video.assert_not_called()


class TestTUIApp(unittest.TestCase):
    def make_app(self):
        screen = FakeScreen()
        app = tui.TUIApp(client=MagicMock(), screen=screen, keys=queue.Queue())
        return app, screen

    def test_input_typing_and_submit(self):
        app, _ = self.make_app()
        for char in "11402450":
            app.handle_key(char)
        self.assertEqual(app.input_value, "11402450")
        app.handle_key(tui.KEY_BACK)
        self.assertEqual(app.input_value, "1140245")
        with patch.object(app, "_start_fetch") as start:
            app.handle_key(tui.KEY_ENTER)
        start.assert_called_once_with("1140245")

    def test_quit_keys(self):
        app, _ = self.make_app()
        app.handle_key("q")  # a valid URL character, not a quit key in input mode
        self.assertEqual(app.input_value, "q")
        self.assertFalse(app.handle_key(tui.KEY_ESC))
        self.assertTrue(app.quit)
        app2, _ = self.make_app()
        self.assertFalse(app2.handle_key(tui.KEY_CTRL_C))

    def test_fetched_event_populates_select_screen(self):
        app, _ = self.make_app()
        target = {
            "type": "playlist",
            "title": " Lessons ",
            "videos": [
                {
                    "title": "A",
                    "duration_formatted": "01:00",
                    "qualities": [{"profile": "720p", "urls": ["u"]}],
                }
            ],
        }
        app.events.put(("fetched", target))
        app.tick()
        self.assertEqual(app.state, tui.TUIApp.S_SELECT)
        self.assertEqual(app.quality_options, ["best", "720p"])

    def test_select_keys(self):
        app, _ = self.make_app()
        app.state = tui.TUIApp.S_SELECT
        app.videos = [{"title": "A"}, {"title": "B"}]
        app.quality_options = ["best", "720p", "360p"]
        app.handle_key(tui.KEY_RIGHT)
        self.assertEqual(app.quality_index, 1)
        app.handle_key(tui.KEY_LEFT)
        self.assertEqual(app.quality_index, 0)
        app.handle_key("a")
        self.assertEqual(app.action, "export")
        app.handle_key("d")
        self.assertTrue(app.editing_dest)
        app.handle_key("x")
        self.assertEqual(app.dest, "./Downloadsx")
        app.handle_key(tui.KEY_ENTER)
        self.assertFalse(app.editing_dest)
        with patch.object(app, "_start_operation") as start:
            app.handle_key(tui.KEY_ENTER)
        start.assert_called_once_with()

    def test_progress_cancel(self):
        app, _ = self.make_app()
        app.state = tui.TUIApp.S_PROGRESS
        app.token = CancellationToken()
        app.handle_key("c")
        self.assertTrue(app.token.is_cancelled())
        self.assertFalse(app.handle_key("q"))

    def test_operation_done_event(self):
        app, _ = self.make_app()
        app.events.put(("operation_done", {"success": 3, "failed": 1, "path": "/out"}))
        app.tick()
        self.assertEqual(app.state, tui.TUIApp.S_DONE)
        self.assertEqual((app.success, app.failed), (3, 1))
        self.assertEqual(app.result_path, "/out")

    def test_render_all_states(self):
        app, screen = self.make_app()
        app.videos = [
            {"title": "A", "duration_formatted": "01:00", "qualities": []}
        ]
        for state in (
            tui.TUIApp.S_INPUT,
            tui.TUIApp.S_LOADING,
            tui.TUIApp.S_SELECT,
            tui.TUIApp.S_PROGRESS,
            tui.TUIApp.S_DONE,
        ):
            app.state = state
            app.render()
        self.assertEqual(len(screen.frames), 5)
        self.assertEqual(len(screen.frames[-1]), 24)


if __name__ == "__main__":
    unittest.main()
