import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import setup
import transcript_layout
import watch


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        paths = {
            "INBOX": "inbox", "TRANSCRIPTS": "transcripts", "QUEUE": "queue",
            "IMPORTS": "selected", "USED_NAMES": "used", "GAP_REPAIR": "gaps",
        }
        for name, folder in paths.items():
            (self.root / folder).mkdir()
            self.replace(watch, name, self.root / folder)
        self.replace(watch, "BUZZ_DB", self.root / "missing.sqlite")
        output = contextlib.redirect_stdout(io.StringIO())
        self.output = output.__enter__()
        self.addCleanup(output.__exit__, None, None, None)

    def replace(self, target, name, value):
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)
        return value


class FindBuzzTest(unittest.TestCase):
    def find(self, pids, helpers=""):
        def run(command, **_):
            self.assertEqual(command[0], "/usr/bin/pgrep")
            self.assertIn("-a", command)
            output = helpers if "-P" in command else pids
            return SimpleNamespace(stdout=output, stderr="", returncode=0 if output else 1)
        with mock.patch.object(watch.subprocess, "run", run):
            return watch.find_buzz()

    def test_not_running(self):
        self.assertIsNone(self.find(""))

    def test_helper_is_not_a_second_app(self):
        self.assertEqual(self.find("10\n11\n", "11\n"), 10)

    def test_two_apps(self):
        with self.assertRaises(watch.MultipleBuzzError):
            self.find("10\n20\n")


class SandboxTest(unittest.TestCase):
    def test_find_buzz_runs_inside_buzz_sandbox(self):
        root = Path(watch.__file__).parent
        result = subprocess.run(
            ["/usr/bin/sandbox-exec", "-p", watch.SANDBOX, sys.executable, "-B", "-c",
             "import watch\ntry: watch.find_buzz()\nexcept watch.MultipleBuzzError: pass"],
            cwd=root, capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)


class QueueTest(WorkspaceTest):
    def test_submit_and_stage_repeated_names(self):
        self.replace(watch, "agent", mock.Mock())
        source = self.root / "강의.m4a"
        source.write_bytes(b"audio")
        watch.submit_files([str(source), str(source)])
        self.assertTrue(source.is_file())
        self.assertTrue(watch.stage_selected_files())
        self.assertTrue((watch.QUEUE / "강의/강의.m4a").is_file())
        self.assertTrue((watch.QUEUE / "강의 (2)/강의 (2).m4a").is_file())
        self.assertFalse(watch.stage_selected_files())

    def test_submit_rejects_unsupported_file(self):
        self.replace(watch, "agent", mock.Mock())
        source = self.root / "note.txt"
        source.write_text("text")
        with self.assertRaises(SystemExit):
            watch.submit_files([str(source)])

    def test_inbox_waits_until_file_settles(self):
        media = watch.INBOX / "수업/강의.wav"
        media.parent.mkdir()
        media.write_bytes(b"audio")
        with mock.patch.object(watch.time, "monotonic", side_effect=[0, 29, 30]):
            seen, staged = watch.scan({})
            self.assertFalse(staged)
            seen, staged = watch.scan(seen)
            self.assertFalse(staged)
            seen, staged = watch.scan(seen)
        self.assertTrue(staged)
        self.assertTrue((watch.QUEUE / "수업/강의/강의.wav").is_file())


class ServiceTest(WorkspaceTest):
    def run_loop(self, steps, find):
        """Run watch(), calling one step after each pass, then stop it like launchd."""
        self.replace(watch, "find_buzz", find)
        self.replace(watch.signal, "signal", mock.Mock())
        remaining = iter(steps)

        def sleep(_):
            step = next(remaining, None)
            if step is None:
                raise SystemExit(0)
            step()
        self.replace(watch.time, "sleep", sleep)
        with self.assertRaises(SystemExit) as stopped:
            watch.watch()
        self.assertEqual(stopped.exception.code, 0)

    def test_reopens_buzz_only_for_new_files(self):
        first, second = mock.Mock(), mock.Mock()
        first.poll.return_value = second.poll.return_value = None
        launch = self.replace(watch, "launch_buzz", mock.Mock(side_effect=[first, second]))

        def quit_buzz():
            first.poll.return_value = 0

        def add_file():
            self.assertEqual(launch.call_count, 1)
            batch = watch.IMPORTS / "import-1"
            batch.mkdir()
            (batch / "a.wav").write_bytes(b"audio")

        self.run_loop([quit_buzz, add_file, lambda: None], lambda: None)
        self.assertEqual(launch.call_count, 2)
        second.terminate.assert_called_once()

    def test_survives_multiple_apps(self):
        launch = self.replace(watch, "launch_buzz", mock.Mock())
        find = mock.Mock(side_effect=watch.MultipleBuzzError("여러 개"))
        self.run_loop([lambda: None, lambda: None], find)
        launch.assert_not_called()
        self.assertEqual(self.output.getvalue().count("여러 개"), 1)


class UninstallTest(WorkspaceTest):
    def test_keeps_recordings(self):
        plugin = self.replace(setup, "PLUGIN", self.root / "plugin")
        plugin.mkdir()
        plist = self.replace(setup, "PLIST", self.root / "agent.plist")
        plist.touch()
        self.replace(setup, "agent", mock.Mock())
        self.replace(setup, "run", mock.Mock())
        recording = watch.TRANSCRIPTS / "a.wav"
        recording.write_bytes(b"audio")
        setup.uninstall()
        setup.agent.assert_called_once_with("stop")
        self.assertFalse(plugin.exists() or plist.exists())
        self.assertTrue(recording.is_file())


class LayoutTest(unittest.TestCase):
    def test_paragraph_text(self):
        roles = {"anchors": [(0, "1"), (5000, "2")], "names": {"1": "강사", "2": "학생"}}
        segments = [(0, 2000, "안녕하세요."), (2000, 4900, "시작합니다."), (5000, 7000, "Question.")]
        self.assertEqual(
            transcript_layout.render(segments, roles),
            "[00:00:00] 강사\n안녕하세요. 시작합니다.\n\n[00:00:05] 학생\nQuestion.\n",
        )


if __name__ == "__main__":
    unittest.main()
