#!/usr/bin/env python3
import argparse
import os
import plistlib
import re
import shutil
import signal
import sqlite3
import subprocess
import tempfile
import time
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RUNTIME = ROOT / ".runtime"
DOWNLOADS = RUNTIME / "downloads"
QUEUE = RUNTIME / "queue"
IMPORTS = RUNTIME / "selected-files"
GAP_REPAIR = RUNTIME / "gap-repair"
USED_NAMES = RUNTIME / "used-names"
INBOX = ROOT / "inbox"
TRANSCRIPTS = ROOT / "transcripts"
APP = Path("/Applications/Buzz.app")
EXECUTABLE = APP / "Contents/MacOS/Buzz"
LABEL = "local.buzz-offline-ko"
DOMAIN = f"gui/{os.getuid()}"
PLIST = Path.home() / "Library/LaunchAgents" / f"{LABEL}.plist"
LOG = RUNTIME / "buzz.log"
BUZZ_DB = Path.home() / "Library/Application Support/Buzz/Buzz.sqlite"
SANDBOX = "(version 1) (allow default) (deny network-outbound (remote ip))"
EXTENSIONS = {
    ".mp3", ".wav", ".m4a", ".ogg", ".opus", ".flac", ".mp4", ".webm",
    ".ogm", ".mov", ".mkv", ".avi", ".wmv",
}
OFFLINE_ENV = {
    "BUZZ_DEFAULT_MODEL_TYPE": "Whisper.cpp",
    "BUZZ_DEFAULT_MODEL_SIZE": "large-v3-turbo",
    "BUZZ_DISABLE_UPDATE_CHECK": "1",
    "BUZZ_DISABLE_TELEMETRY": "1",
    "HF_HUB_OFFLINE": "1",
    "PIP_NO_INDEX": "1",
    "PYTHONUNBUFFERED": "1",
}


class MultipleBuzzError(RuntimeError):
    pass


def launchctl(*args, check=True, **kwargs):
    return subprocess.run(["/bin/launchctl", *args], check=check, **kwargs)


def agent(action):
    target = f"{DOMAIN}/{LABEL}"
    service = launchctl("print", target, check=False, capture_output=True, text=True)
    loaded = service.returncode == 0
    if action == "status":
        show_status(service.stdout if loaded else "")
        return
    if action == "stop":
        if loaded:
            launchctl("bootout", target)
        return
    if loaded:
        # Restarting the resident watcher also reopens Buzz if it was closed.
        restart = ["-k"] if find_buzz() is None else []
        launchctl("kickstart", *restart, target)
        return
    RUNTIME.mkdir(parents=True, exist_ok=True)
    plist = {
        "Label": LABEL,
        "ProgramArguments": ["/usr/bin/python3", str(Path(__file__).resolve()), "run"],
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},
        "StandardOutPath": str(LOG),
        "StandardErrorPath": str(LOG),
    }
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    with PLIST.open("wb") as output:
        plistlib.dump(plist, output)
    launchctl("bootstrap", DOMAIN, str(PLIST))


def count_media(directory):
    if not directory.is_dir():
        return 0
    return sum(
        path.is_file() and path.suffix.lower() in EXTENSIONS
        and not any(part.startswith(".") for part in path.relative_to(directory).parts)
        # Buzz writes temporary conversions such as recording.m4a.wav beside the source.
        and Path(path.stem).suffix.lower() not in EXTENSIONS
        for path in directory.rglob("*")
    )


def show_status(service):
    pid = re.search(r"^\tpid = (\d+)", service, re.M)
    if pid:
        watcher = f"실행 중 (PID {pid[1]})"
    else:
        watcher = "멈춤 (watch.py start로 다시 시작하세요)" if service else "중지됨"
    try:
        buzz = find_buzz()
        app = f"실행 중 (PID {buzz})" if buzz else "꺼져 있음 (새 녹음이 들어오면 자동으로 열립니다)"
    except MultipleBuzzError as error:
        app = str(error)
    print(f"자동 전사: {watcher}")
    print(f"Buzz: {app}")
    print(f"대기·처리 중: {count_media(INBOX) + count_media(IMPORTS) + count_media(QUEUE)}개")
    print(f"완료된 녹음: {count_media(TRANSCRIPTS)}개")
    print(f"로그: {LOG}")


def stage(path, relative):
    destination = QUEUE / relative.parent
    finished = TRANSCRIPTS / relative.parent
    reservations = USED_NAMES / relative.parent
    destination.mkdir(parents=True, exist_ok=True)
    reservations.mkdir(parents=True, exist_ok=True)
    used_names = {
        (item.name if item.is_dir() else item.stem).casefold()
        for directory in (destination, finished, reservations) if directory.is_dir()
        for item in directory.iterdir()
    }
    stem = path.stem
    suffix = path.suffix
    # Buzz ignores temporary conversions such as recording.m4a.wav.
    if Path(stem).suffix.lower() in EXTENSIONS or "_speech.mp3" in path.name:
        stem = stem.replace("_speech.mp3", "_speech-mp3") + " (audio)"
    candidate = stem
    number = 2
    while candidate.casefold() in used_names:
        candidate = f"{stem} ({number})"
        number += 1
    # The inbox and queue share a filesystem, so Buzz sees the complete file.
    new_name = candidate + suffix
    job_reservations = reservations / candidate
    job_reservations.mkdir()
    reservation = job_reservations / new_name
    reservation.touch(exist_ok=False)
    job_queue = destination / candidate
    staging = Path(tempfile.mkdtemp(prefix=".queue-", dir=destination))
    staged_file = staging / new_name
    try:
        path.rename(staged_file)
        staging.rename(job_queue)
    except OSError:
        if staged_file.exists():
            staged_file.rename(path)
        staging.rmdir()
        reservation.unlink()
        job_reservations.rmdir()
        raise
    print(f"Queued: {relative}", flush=True)


def scan(previous):
    current = {}
    staged = False
    now = time.monotonic()
    for directory, subdirectories, names in os.walk(INBOX):
        subdirectories[:] = [name for name in subdirectories if not name.startswith(".")]
        for name in names:
            path = Path(directory) / name
            if name.startswith(".") or path.suffix.lower() not in EXTENSIONS or path.is_symlink():
                continue
            try:
                info = path.stat()
                if not path.is_file() or not info.st_size:
                    continue
                signature = (info.st_ino, info.st_size, info.st_mtime_ns)
                last_signature, since = previous.get(path, (None, now))
                if signature != last_signature:
                    since = now
                if now - since >= 30:
                    stage(path, path.relative_to(INBOX))
                    staged = True
                else:
                    current[path] = (signature, since)
            except OSError as error:
                print(f"Queue error: {path}: {error}", flush=True)
    return current, staged


def pgrep_buzz(*options):
    # -a includes ancestors: submit runs as a child of Buzz.
    result = subprocess.run(["/usr/bin/pgrep", "-a", "-x", *options, "Buzz"], capture_output=True, text=True)
    if result.returncode > 1:
        raise OSError(result.stderr.strip() or "Buzz 실행 상태를 확인할 수 없습니다.")
    return {int(pid) for pid in result.stdout.split()}


def find_buzz():
    found = pgrep_buzz()
    if not found:
        return None
    # Buzz's multiprocessing helpers share its name but are children of the app.
    # Buzz's sandbox blocks setuid programs, so /bin/ps cannot be used here.
    helpers = pgrep_buzz("-P", ",".join(map(str, sorted(found))))
    apps = sorted(found - helpers)
    if len(apps) > 1:
        raise MultipleBuzzError("Buzz가 여러 개 열려 있습니다. 하나만 남기고 다시 시도하세요.")
    return apps[0] if apps else None


def submit_files(file_paths):
    agent("start")
    IMPORTS.mkdir(parents=True, exist_ok=True)
    errors = []
    for name in file_paths:
        source = Path(name).resolve()
        try:
            if not source.is_file() or not source.stat().st_size or source.suffix.lower() not in EXTENSIONS:
                raise OSError("지원하는 녹음 파일을 찾을 수 없습니다.")
            with tempfile.TemporaryDirectory(prefix=".import-", dir=IMPORTS) as temp:
                staging = Path(temp)
                copy = staging / source.name.lstrip(".")
                ready = IMPORTS / staging.name[1:]
                if source.is_relative_to(INBOX):
                    staging.rename(ready)
                    try:
                        source.rename(ready / copy.name)
                    except OSError:
                        ready.rmdir()
                        raise
                else:
                    shutil.copyfile(source, copy)
                    staging.rename(ready)
        except OSError as error:
            errors.append(f"{source.name}: {error}")
    if errors:
        raise SystemExit("\n".join(errors))


def stage_selected_files():
    staged = False
    for batch in IMPORTS.iterdir():
        if batch.name.startswith(".") or not batch.is_dir():
            continue
        try:
            files = list(batch.iterdir())
            if not files:
                continue
            for media in files:
                stage(media, Path(media.name))
                staged = True
            batch.rmdir()
        except OSError as error:
            print(f"File import error: {error}", flush=True)
    return staged


def group_legacy_recording(db, job_id, old_name, archive):
    # Link before updating Buzz so an interrupted migration keeps the old files.
    files = [archive]
    files.extend(
        sidecar for suffix in (".txt", ".srt", ".vtt")
        if (sidecar := archive.with_suffix(suffix)).is_file()
    )
    stem = archive.stem
    for number in range(1, 10000):
        folder = archive.parent / (stem if number == 1 else f"{stem} ({number})")
        if folder.is_symlink() or (folder.exists() and not folder.is_dir()):
            continue
        folder.mkdir(exist_ok=True)
        sources = {file.name: file for file in files}
        if all(item.name in sources and item.samefile(sources[item.name]) for item in folder.iterdir()):
            break
    else:
        raise OSError(f"Cannot group {archive}")

    for file in files:
        target = folder / file.name
        if not target.exists():
            os.link(file, target)

    with db:
        updated = db.execute(
            """UPDATE transcription SET file = ?, output_folder = ?
               WHERE id = ? AND file = ? AND status = 'completed'""",
            (str(folder / archive.name), str(folder), job_id, old_name),
        ).rowcount
    if updated:
        for file in files:
            if file.samefile(folder / file.name):
                file.unlink()
        print(f"Grouped Buzz recording: {folder.relative_to(TRANSCRIPTS)}", flush=True)


def relink_archived_audio(group_existing=False):
    # Buzz 1.4.5 moves finished recordings without updating the playback path.
    if not BUZZ_DB.is_file():
        return
    queue_prefix = f"{QUEUE}/"
    archive_prefix = f"{TRANSCRIPTS}/" if group_existing else queue_prefix
    try:
        with closing(sqlite3.connect(f"{BUZZ_DB.as_uri()}?mode=rw", uri=True, timeout=0.5)) as db:
            rows = db.execute(
                """SELECT id, file, output_folder FROM transcription
                   WHERE status = 'completed' AND source = 'folder_watch'
                   AND (instr(file, ?) = 1 OR instr(file, ?) = 1)""",
                (queue_prefix, archive_prefix),
            ).fetchall()
            for job_id, old_name, output_folder in rows:
                old_path = Path(old_name)
                in_queue = old_name.startswith(queue_prefix)
                relative = old_path.relative_to(QUEUE if in_queue else TRANSCRIPTS)
                archive = TRANSCRIPTS / relative
                if ".." in relative.parts or output_folder != str(archive.parent):
                    continue
                if in_queue and old_path.exists():
                    continue
                if not (USED_NAMES / relative).is_file() or not archive.is_file():
                    continue

                if group_existing and archive.parent.name != archive.stem:
                    group_legacy_recording(db, job_id, old_name, archive)
                    continue
                if in_queue:
                    with db:
                        db.execute(
                            """UPDATE transcription SET file = ?
                               WHERE id = ? AND file = ? AND status = 'completed'""",
                            (str(archive), job_id, old_name),
                        )
                    print(f"Restored Buzz playback: {relative}", flush=True)
    except (OSError, sqlite3.Error) as error:
        print(f"Buzz archive: {error}", flush=True)


def launch_buzz():
    return subprocess.Popen(
        ["/usr/bin/sandbox-exec", "-p", SANDBOX, str(EXECUTABLE)],
        env={**os.environ, **OFFLINE_ENV},
    )


def watch():
    relink_archived_audio(group_existing=True)
    gap_worker = None
    if (GAP_REPAIR / "enabled-at").is_file():
        gap_worker = subprocess.Popen(
            ["/usr/bin/sandbox-exec", "-p", SANDBOX, "/usr/bin/python3", str(ROOT / "repair_gaps.py")],
            env={**os.environ, **OFFLINE_ENV},
        )

    def stop(_signal, _frame):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, stop)
    process = None
    try:
        IMPORTS.mkdir(parents=True, exist_ok=True)
        previous = {}
        launch = True
        last_error = None
        while True:
            # Stay alive after Buzz quits and reopen it only when new files arrive.
            if process is not None and process.poll() is not None:
                process = None
            launch = stage_selected_files() or launch
            previous, staged = scan(previous)
            launch = staged or launch
            error = None
            try:
                if process is not None or find_buzz() is not None:
                    launch = False
                elif launch:
                    process = launch_buzz()
                    launch = False
            except MultipleBuzzError as problem:
                error = str(problem)
            if error and error != last_error:
                print(error, flush=True)
            last_error = error
            relink_archived_audio()
            time.sleep(2)
    finally:
        if gap_worker and gap_worker.poll() is None:
            gap_worker.terminate()
            gap_worker.wait()
        if process is not None and process.poll() is None:
            process.terminate()
            process.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("start", "stop", "status", "run", "submit"))
    parser.add_argument("files", nargs="*")
    args = parser.parse_args()
    if args.action == "run":
        raise SystemExit(watch())
    try:
        if args.action == "submit":
            if not args.files:
                parser.error("submit requires at least one file")
            submit_files(args.files)
        else:
            agent(args.action)
    except MultipleBuzzError as error:
        raise SystemExit(str(error))
