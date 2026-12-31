"""Reading layout for Buzz transcripts with optional Samsung voice labels."""

import json
import re
from bisect import bisect_right
from collections import defaultdict
from pathlib import Path
from tempfile import NamedTemporaryFile

SAMSUNG_CUE = re.compile(r"^\s*발화자\s*(\d+)\s*\((\d+(?::\d{2}){1,2})\)\s*$", re.M)
SENTENCE_END = re.compile(r"""[.!?。！？]["'”’)]*$""")


def clock(milliseconds, fraction=False):
    seconds, remainder = divmod(milliseconds, 1000)
    minutes, second = divmod(seconds, 60)
    hour, minute = divmod(minutes, 60)
    visible = f"{hour:02d}:{minute:02d}:{second:02d}"
    return f"{visible},{remainder:03d}" if fraction else visible


def parse_samsung(path, duration_ms):
    raw = path.read_bytes()
    codec = "utf-16" if raw.startswith((b"\xfe\xff", b"\xff\xfe")) else "utf-8-sig"
    text = raw.decode(codec)
    anchors = {}
    previous = -1
    for number, timestamp in SAMSUNG_CUE.findall(text):
        seconds = 0
        for part in timestamp.split(":"):
            seconds = seconds * 60 + int(part)
        milliseconds = seconds * 1000
        if milliseconds < previous:
            raise ValueError("삼성 전사본의 시작 시각이 순서대로 되어 있지 않습니다.")
        anchors[milliseconds] = number
        previous = milliseconds
    if len(anchors) < 2 or abs(previous - duration_ms) > 45_000:
        raise ValueError("삼성 전사본의 형식이나 마지막 시각이 녹음과 맞지 않습니다.")
    return {"anchors": list(anchors.items()), "names": {}}


def role_path(media):
    return media.with_suffix(".역할.json")


def read_roles(media):
    if media is not None and role_path(media).is_file():
        return json.loads(role_path(media).read_text(encoding="utf-8"))
    return {"anchors": [], "names": {}}


def replace_text(path, text):
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(text)
            stream.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def write_roles(media, roles):
    replace_text(role_path(media), json.dumps(roles, ensure_ascii=False, indent=2) + "\n")


def cue_voice(start, end, anchors, starts):
    if not anchors or end <= starts[0]:
        return ""
    index = max(bisect_right(starts, start) - 1, 0)
    coverage = defaultdict(int)
    for i in range(index, len(anchors)):
        left, number = anchors[i]
        if left >= end:
            break
        right = starts[i + 1] if i + 1 < len(starts) else end
        coverage[number] += max(0, min(right, end) - max(left, start))
    return max(coverage, key=coverage.get, default="")


def paragraphs(segments, roles):
    anchors = roles["anchors"]
    starts = [ms for ms, _ in anchors]
    names = roles["names"]
    words = []
    previous_end = 0
    previous_voice = ""
    length = 0
    start_of_paragraph = 0
    for start, end, text in segments:
        text = " ".join(text.split())
        if not text:
            continue
        voice = cue_voice(start, max(end, start + 1), anchors, starts)
        if words and (
            voice != previous_voice
            or start - previous_end >= 2600
            or (start - start_of_paragraph >= 24_000 and SENTENCE_END.search(words[-1]))
            or start - start_of_paragraph >= 42_000
            or length + len(text) > 385
        ):
            yield start_of_paragraph, names.get(previous_voice, f"발화자 {previous_voice}" if previous_voice else ""), " ".join(words)
            words = []
            length = 0
        if not words:
            start_of_paragraph = start
            previous_voice = voice
            previous_end = end
        words.append(text)
        length += len(text) + 1
        previous_end = max(end, previous_end)
    if words:
        yield start_of_paragraph, names.get(previous_voice, f"발화자 {previous_voice}" if previous_voice else ""), " ".join(words)


def render(segments, roles):
    blocks = []
    for start, label, text in paragraphs(segments, roles):
        heading = f"[{clock(start)}]"
        if label:
            heading += f" {label}"
        blocks.append(f"{heading}\n{text}")
    return "\n\n".join(blocks) + ("\n" if blocks else "")
