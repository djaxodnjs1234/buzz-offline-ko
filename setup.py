#!/usr/bin/env python3
import argparse
from datetime import datetime
import hashlib
import plistlib
import shutil
import subprocess
import tempfile
from pathlib import Path

from automatic_roles import EMBEDDING, ENGINE, ENGINE_PACKAGE, ROLE_MODELS, SEGMENTATION, SEGMENTATION_PACKAGE
from watch import APP, DOWNLOADS, GAP_REPAIR, INBOX, QUEUE, ROOT, RUNTIME, PLIST, TRANSCRIPTS, agent

VERSION = "1.4.5"
DMG = f"Buzz-{VERSION}-mac-ARM64.dmg"
RELEASE = f"https://github.com/chidiwilliams/buzz/releases/download/v{VERSION}"
REVISION = "5359861c739e955e79d9a303bcbc70fb988958b1"
MODEL_REPO = f"https://huggingface.co/ggerganov/whisper.cpp/resolve/{REVISION}"
WEIGHTS = "ggml-large-v3-turbo.bin"
ENCODER = "ggml-large-v3-turbo-encoder.mlmodelc"
PLUGIN = Path.home() / "Library/Caches/Buzz/plugins/buzz_finder"
CACHE = Path.home() / "Library/Caches/Buzz/models/models--ggerganov--whisper.cpp"
SNAPSHOT = CACHE / "snapshots" / REVISION
HASHES = {
    ENGINE_PACKAGE + ".tar.bz2": "3cc8adbcccd438e6246c830ad27dff1bae7606fe83353a0af513b4c920dda824",
    SEGMENTATION_PACKAGE + ".tar.bz2": "24615ee884c897d9d2ba09bb4d30da6bb1b15e685065962db5b02e76e4996488",
    EMBEDDING.name: "ad4a1802485d8b34c722d2a9d04249662f2ece5d28a7a039063ca22f515a789e",
    DMG: "db705058144c859e15d410e11a2b7a4b6faeb6994aab8e8101bd0bb5a05a06a8",
    WEIGHTS: "1fc70f774d38eb169993ac391eea357ef47c88757ef72ee5943879b7e8e2bc69",
    ENCODER + ".zip": "84bedfe895bd7b5de6e8e89a0803dfc5addf8c0c5bc4c937451716bf7cf7988a",
}


def run(*args):
    return subprocess.run(args, check=True)


def verify(path, expected):
    sha = hashlib.sha256()
    with path.open("rb") as source:
        while data := source.read(4 * 1024 * 1024):
            sha.update(data)
    if sha.hexdigest() != expected:
        raise SystemExit(f"SHA-256 불일치: {path}")


def download(directory, name, base):
    path = directory / name
    part = directory / (name + ".part")
    if path.exists():
        verify(path, HASHES[name])
        return path

    for attempt in range(5):
        result = subprocess.run([
            "/usr/bin/curl", "--fail", "--location", "--connect-timeout", "30",
            "--speed-time", "45", "--speed-limit", "1024", "--continue-at", "-",
            "--output", str(part), f"{base}/{name}",
        ])
        if result.returncode == 0:
            break
        if attempt == 4:
            result.check_returncode()

    verify(part, HASHES[name])
    part.rename(path)
    return path


def install_app(directory):
    if APP.exists():
        with (APP / "Contents/Info.plist").open("rb") as source:
            version = plistlib.load(source)["CFBundleShortVersionString"]
        if version != VERSION:
            raise SystemExit(f"{APP}에 Buzz {version}이 이미 설치되어 있습니다.")
        return

    disk = download(directory, DMG, RELEASE)
    with tempfile.TemporaryDirectory() as mount:
        run("/usr/bin/hdiutil", "attach", "-nobrowse", "-readonly",
            "-mountpoint", mount, str(disk))
        try:
            with tempfile.TemporaryDirectory(prefix=".buzz-", dir=APP.parent) as staging:
                candidate = Path(staging) / APP.name
                run("/usr/bin/ditto", str(Path(mount) / APP.name), str(candidate))
                candidate.rename(APP)
        finally:
            run("/usr/bin/hdiutil", "detach", mount)


def install_model(directory):
    if not ((SNAPSHOT / ".buzz_complete").is_file()
            and (SNAPSHOT / WEIGHTS).is_file() and (SNAPSHOT / ENCODER).is_dir()):
        weights = download(directory, WEIGHTS, MODEL_REPO)
        encoder_zip = download(directory, ENCODER + ".zip", MODEL_REPO)
        SNAPSHOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=SNAPSHOT) as staging:
            staging = Path(staging)
            run("/usr/bin/ditto", str(weights), str(staging / WEIGHTS))
            run("/usr/bin/ditto", "-x", "-k", str(encoder_zip), str(staging / "encoder"))
            extracted = staging / "encoder"
            encoder = extracted / ENCODER
            if not encoder.is_dir():
                encoder = extracted
            if not (SNAPSHOT / ENCODER).is_dir():
                encoder.rename(SNAPSHOT / ENCODER)
            (staging / WEIGHTS).replace(SNAPSHOT / WEIGHTS)
        (SNAPSHOT / ".buzz_complete").touch()
    refs = CACHE / "refs"
    refs.mkdir(parents=True, exist_ok=True)
    (refs / "main").write_text(REVISION, encoding="ascii")


def install_role_models():
    origin = "https://github.com/k2-fsa/sherpa-onnx/releases/download"
    ROLE_MODELS.mkdir(parents=True, exist_ok=True)
    if not ENGINE.is_file():
        archive = download(ROLE_MODELS, ENGINE_PACKAGE + ".tar.bz2", f"{origin}/v2.0.4")
        run("/usr/bin/tar", "-xf", str(archive), "-C", str(ROLE_MODELS), f"{ENGINE_PACKAGE}/lib",
            str(ENGINE.relative_to(ROLE_MODELS)))
    if not SEGMENTATION.is_file():
        archive = download(ROLE_MODELS, SEGMENTATION_PACKAGE + ".tar.bz2", f"{origin}/speaker-segmentation-models")
        run("/usr/bin/tar", "-xf", str(archive), "-C", str(ROLE_MODELS), str(SEGMENTATION.relative_to(ROLE_MODELS)))
    download(ROLE_MODELS, EMBEDDING.name, f"{origin}/speaker-recongition-models")


def install_finder_plugin():
    directory = PLUGIN
    directory.mkdir(parents=True, exist_ok=True)
    for source in (ROOT / "transcript_layout.py", ROOT / "buzz_finder/task_list.py", ROOT / "buzz_finder/plugin.py"):
        temporary = directory / f"{source.name}.tmp"
        temporary.write_bytes(source.read_bytes())
        temporary.replace(directory / source.name)
    location = directory / "project-path.tmp"
    location.write_text(str(ROOT), encoding="utf-8")
    location.replace(directory / "project-path")


def configure(language):
    # Buzz 1.4.5 uses Qt native preferences. Qt maps group slashes to dots.
    preferences = {
        "force-cpu": ("-bool", "false"),
        "plugins.enabled.buzz_finder": ("-bool", "true"),
        "reduce-gpu-memory": ("-bool", "false"),
        "prevent-sleep-while-transcribing": ("-bool", "true"),
        "transcriber.default-export-file-name": ("-string", "{{ input_file_name }}"),
        "preferences.folder_watch.enabled": ("-bool", "true"),
        "preferences.folder_watch.input_folder": ("-string", str(QUEUE)),
        "preferences.folder_watch.output_directory": ("-string", str(TRANSCRIPTS)),
        "preferences.folder_watch.delete_processed_files": ("-bool", "false"),
        "preferences.folder_watch.file_transcription_options.enable_llm_translation": ("-bool", "false"),
        "preferences.folder_watch.file_transcription_options.extract_speech": ("-bool", "false"),
        "preferences.folder_watch.file_transcription_options.word_level_timings": ("-bool", "false"),
        "preferences.folder_watch.file_transcription_options.output_formats": ("-array", "txt", "srt"),
    }
    for key, args in preferences.items():
        run("/usr/bin/defaults", "write", "com.buzz", key, *args)
    options = "preferences.folder_watch.file_transcription_options"
    for key in ("model", "task", "language"):
        subprocess.run(
            ["/usr/bin/defaults", "delete", "com.buzz", f"{options}.{key}"],
            stderr=subprocess.DEVNULL,
        )
    for key in ("file_transcriber.language", "recording-transcriber.language"):
        subprocess.run(
            ["/usr/bin/defaults", "delete", "com.buzz", key],
            stderr=subprocess.DEVNULL,
        )
    if language != "auto":
        run("/usr/bin/defaults", "write", "com.buzz", f"{options}.language", "-string", language)


def uninstall():
    agent("stop")
    PLIST.unlink(missing_ok=True)
    if PLUGIN.is_dir():
        shutil.rmtree(PLUGIN)
    for key in ("plugins.enabled.buzz_finder", "preferences.folder_watch.enabled"):
        run("/usr/bin/defaults", "write", "com.buzz", key, "-bool", "false")
    print(f"자동 전사 연동을 제거했습니다. 녹음과 전사본은 그대로 있습니다: {TRANSCRIPTS}")
    print(f"Buzz 앱({APP})과 모델({CACHE})도 남아 있습니다. 필요 없으면 직접 삭제하세요.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--downloads", type=Path, default=DOWNLOADS)
    parser.add_argument("--app-only", action="store_true")
    parser.add_argument("--language", choices=("auto", "en", "ko"), default="auto")
    parser.add_argument("--uninstall", action="store_true", help="연동만 제거하고 녹음, 앱, 모델은 남깁니다")
    args = parser.parse_args()
    if args.uninstall:
        uninstall()
        return
    if subprocess.check_output(["/usr/bin/uname", "-m"], text=True).strip() != "arm64":
        raise SystemExit("Apple Silicon의 ARM64 터미널에서 실행하세요.")
    directory = args.downloads.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    install_app(directory)
    if args.app_only:
        return
    install_model(directory)
    install_role_models()
    agent("stop")
    for path in (INBOX, QUEUE, TRANSCRIPTS, RUNTIME):
        path.mkdir(parents=True, exist_ok=True)
    install_finder_plugin()
    configure(args.language)
    GAP_REPAIR.mkdir(parents=True, exist_ok=True)
    enabled_at = GAP_REPAIR / "enabled-at"
    if not enabled_at.exists():
        enabled_at.write_text(datetime.now().isoformat(), encoding="ascii")
    agent("start")
    print(f"전사할 파일을 여기에 넣으세요: {ROOT / 'inbox'}")


if __name__ == "__main__":
    main()
