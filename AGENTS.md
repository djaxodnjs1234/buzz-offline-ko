# Repository Guidelines

## Project Structure & Module Organization

This project runs offline Korean and English transcription with Buzz 1.4.5 on Apple Silicon macOS.

- `setup.py` installs Buzz and local models, registers the plugin, and configures the LaunchAgent.
- `watch.py` is the resident service. It handles file intake, queueing, and archived recording paths, and reopens Buzz when new files arrive.
- `repair_gaps.py` rechecks speech gaps and refreshes exports. `automatic_roles.py` assigns speaker roles, and `transcript_layout.py` formats readable transcripts.
- `buzz_finder/plugin.py` adds Finder actions, paragraph playback, and transcript tools to Buzz through PyQt6. `buzz_finder/task_list.py` orders and colors the job list.
- `tests/` holds unit tests that need neither Buzz nor models. `docs/images/` holds the README diagrams.
- `inbox/`, `transcripts/`, and `.runtime/` hold local recordings, exports, and working files. Keep their contents out of Git.

## Build, Test, and Development Commands

Run these commands from the repository root using macOS Python.

- `/usr/bin/python3 setup.py` installs or refreshes the integration and starts the watcher. Quit Buzz first. The first installation downloads the app and models.
- `/usr/bin/python3 watch.py status` checks the LaunchAgent. Use `start` or `stop` in place of `status` to control it.
- `/usr/bin/python3 watch.py submit /path/to/sample.wav` queues a recording. To exercise folder watching, place a copy in `inbox/` and allow 30 seconds for it to settle.
- `/usr/bin/python3 -m py_compile *.py buzz_finder/*.py` checks Python syntax without starting Buzz.
- `/usr/bin/python3 -m unittest discover -s tests` runs the unit tests. The task list tests are skipped unless PyQt6 is installed.
- `/usr/bin/python3 setup.py --uninstall` removes the integration and keeps recordings, the app, and models.

## Coding Style & Naming Conventions

Use four-space indentation, `snake_case` for functions and variables, `PascalCase` for classes, and `UPPER_CASE` for constants. Follow existing `pathlib.Path` and explicit UTF-8 conventions. Keep new user-facing Buzz text consistent with the Korean interface. The repository has no configured formatter or linter.

## Testing Guidelines

Run the unit tests after changing Python code. GitHub Actions runs them with the syntax check. There is no coverage target. For an end-to-end check, submit a short, shareable Korean and English recording with Buzz running. Verify that `transcripts/` contains the archived recording, readable TXT, and timed SRT. For plugin changes, also verify Finder actions and playback from a paragraph timestamp in Buzz.

## Commit & Pull Request Guidelines

There is no commit history yet. Use concise, imperative subjects such as `Preserve nested inbox paths`. In pull requests, describe the change, list the checks you ran, link related issues when available, and include screenshots for visible Buzz changes. Use shareable samples in screenshots and logs.
