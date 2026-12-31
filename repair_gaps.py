"""Recover missed speech in completed, automatically transcribed Buzz recordings."""

import json
import re
import sqlite3
import subprocess
import tempfile
import time
from contextlib import closing
from pathlib import Path

from automatic_roles import classify
from transcript_layout import clock, read_roles, render, replace_text, role_path, write_roles
from watch import APP, BUZZ_DB, GAP_REPAIR, TRANSCRIPTS

FRAMEWORKS = APP / "Contents/Frameworks"
WHISPER = FRAMEWORKS / "buzz/whisper_cpp/whisper-cli"
VAD = WHISPER.with_name("ggml-silero-v6.2.0.bin")
MODEL_REPO = Path.home() / "Library/Caches/Buzz/models/models--ggerganov--whisper.cpp"
SILENCE = re.compile(r"silence_(start|end): ([-\d.eE+]+)")
MIN_GAP = 2400
MAX_CLIP = 25_000


def possible_speech(media):
    duration = float(subprocess.check_output([
        str(FRAMEWORKS / "ffprobe"), "-v", "error",
        "-show_entries", "format=duration", "-of", "csv=p=0", str(media),
    ], text=True).strip())
    result = subprocess.run([
        str(FRAMEWORKS / "ffmpeg"), "-nostdin", "-hide_banner", "-i", str(media),
        "-map", "0:a:0", "-af", "silencedetect=noise=-43dB:duration=0.7",
        "-f", "null", "-",
    ], stderr=subprocess.PIPE, text=True, check=True)
    cursor = 0
    silent = False
    for kind, value in SILENCE.findall(result.stderr):
        position = max(0, round(float(value) * 1000))
        if kind == "start":
            if not silent and position > cursor:
                yield cursor, position
            silent = True
        else:
            cursor = position
            silent = False
    end = round(duration * 1000)
    if not silent and end > cursor:
        yield cursor, end


def uncovered_speech(segments, intervals):
    index = 0
    for start, end in intervals:
        while index < len(segments) and segments[index][1] <= start:
            index += 1
        cursor = start
        for i in range(index, len(segments)):
            left, right, _ = segments[i]
            if left >= end:
                break
            if left - cursor >= MIN_GAP:
                yield cursor, left
            cursor = max(cursor, right)
        if end - cursor >= MIN_GAP:
            yield cursor, end


def recover_gaps(media, segments):
    gaps = list(uncovered_speech(segments, possible_speech(media)))
    if not gaps:
        return []
    revision = (MODEL_REPO / "refs/main").read_text().strip()
    model = MODEL_REPO / "snapshots" / revision / "ggml-large-v3-turbo.bin"
    recovered = []
    with tempfile.TemporaryDirectory(prefix="clip-", dir=GAP_REPAIR) as directory:
        wave = Path(directory) / "gap.wav"
        output = Path(directory) / "gap.json"
        for gap_start, gap_end in gaps:
            for start in range(gap_start, gap_end, MAX_CLIP):
                end = min(start + MAX_CLIP, gap_end)
                if end - start < 1000:
                    continue
                subprocess.run([
                    str(FRAMEWORKS / "ffmpeg"), "-y", "-nostdin", "-v", "error",
                    "-ss", f"{start / 1000:.3f}", "-i", str(media), "-t", f"{(end - start) / 1000:.3f}",
                    "-map", "0:a:0", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wave),
                ], check=True)
                output.unlink(missing_ok=True)
                result = subprocess.run([
                    str(WHISPER), "-m", str(model), "-l", "auto", "-f", str(wave), "-t", "4",
                    "--vad", "--vad-model", str(VAD), "--suppress-nst", "--max-context", "0",
                    "-oj", "-of", str(output.with_suffix("")),
                ], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
                if result.returncode and "no speech" not in result.stderr.lower():
                    raise RuntimeError(result.stderr.strip().splitlines()[-1] if result.stderr else "Whisper failed")
                if not output.is_file():
                    continue
                for item in json.loads(output.read_text(encoding="utf-8"))["transcription"]:
                    words = item["text"].strip()
                    left = start + max(0, item["offsets"]["from"])
                    right = min(end, start + item["offsets"]["to"])
                    if words and right > left:
                        recovered.append((left, right, words))
    return recovered


def export(media, segments, update_srt):
    if not role_path(media).exists():
        try:
            roles = classify(media, segments)
            if not role_path(media).exists():
                write_roles(media, roles)
            print(f"Automatic roles saved: {media.name}", flush=True)
        except (OSError, ValueError, subprocess.CalledProcessError) as error:
            print(f"Automatic roles failed: {media.name}: {error}", flush=True)
    replace_text(media.with_suffix(".txt"), render(segments, read_roles(media)))
    if update_srt:
        subtitles = "".join(
            f"{i}\n{clock(start, fraction=True)} --> {clock(end, fraction=True)}\n{content.strip()}\n\n"
            for i, (start, end, content) in enumerate(segments, 1)
        )
        replace_text(media.with_suffix(".srt"), subtitles)


def read_segments(db, job_id):
    return db.execute(
        """SELECT start_time, end_time, text FROM transcription_segment
           WHERE transcription_id = ? ORDER BY start_time, id""",
        (job_id,),
    ).fetchall()


def database():
    return closing(sqlite3.connect(f"{BUZZ_DB.as_uri()}?mode=rw", uri=True, timeout=5))


def repair(job_id, media, marker, automatic_language=True):
    with database() as db:
        segments = read_segments(db, job_id)
    if not segments:
        marker.write_text("done")
        return
    if not marker.exists():
        try:
            extra = recover_gaps(media, segments) if automatic_language else []
        except (OSError, ValueError, RuntimeError, KeyError, subprocess.CalledProcessError) as error:
            print(f"Gap repair failed: {media.name}: {error}", flush=True)
            extra = []
        if not extra:
            export(media, segments, update_srt=False)
            marker.write_text("done")
            return
        with database() as db, db:
            db.execute("BEGIN IMMEDIATE")
            if read_segments(db, job_id) != segments:
                return
            marker.write_text("pending")
            db.executemany(
                """INSERT INTO transcription_segment (transcription_id, start_time, end_time, text)
                   VALUES (?, ?, ?, ?)""",
                [(job_id, start, end, text) for start, end, text in extra],
            )
        print(f"Filled {len(extra)} missed transcript segments: {media.name}", flush=True)

    with database() as db:
        export(media, read_segments(db, job_id), update_srt=True)
    marker.write_text("done")


def main():
    after = (GAP_REPAIR / "enabled-at").read_text().strip()
    failed = set()
    while True:
        try:
            with database() as db:
                rows = db.execute(
                    """SELECT id, file, language FROM transcription WHERE status = 'completed'
                       AND source = 'folder_watch' AND time_ended >= ?
                       AND instr(file, ?) = 1 ORDER BY time_ended""",
                    (after, f"{TRANSCRIPTS}/"),
                ).fetchall()
            for job_id, name, language in rows:
                media = Path(name)
                marker = GAP_REPAIR / f"{job_id}.status"
                if job_id in failed or (marker.is_file() and marker.read_text() == "done"):
                    continue
                if not all(path.is_file() for path in (media, media.with_suffix(".txt"), media.with_suffix(".srt"))):
                    continue
                try:
                    repair(job_id, media, marker, automatic_language=language in (None, '', 'auto'))
                except (OSError, sqlite3.Error, ValueError, KeyError, RuntimeError, subprocess.CalledProcessError) as error:
                    failed.add(job_id)
                    print(f"Gap repair failed: {media.name}: {error}", flush=True)
        except sqlite3.Error as error:
            print(f"Gap repair queue: {error}", flush=True)
        time.sleep(5)


if __name__ == "__main__":
    main()
