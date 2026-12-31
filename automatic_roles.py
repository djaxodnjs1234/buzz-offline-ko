"""Estimate classroom roles from local speaker turns and the transcript."""

import re
import subprocess
import tempfile
from collections import Counter, defaultdict

from watch import APP, RUNTIME

ROLE_MODELS = RUNTIME / "role-models"
ENGINE_PACKAGE = "sherpa-onnx-v2.0.4-osx-arm64-shared-no-tts"
SEGMENTATION_PACKAGE = "sherpa-onnx-pyannote-segmentation-3-0"
ENGINE = ROLE_MODELS / ENGINE_PACKAGE / "bin/sherpa-onnx-offline-speaker-diarization"
SEGMENTATION = ROLE_MODELS / SEGMENTATION_PACKAGE / "model.int8.onnx"
EMBEDDING = ROLE_MODELS / "nemo_en_titanet_small.onnx"
TURN = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*--\s*(\d+(?:\.\d+)?)\s+speaker_(\d+)\b", re.M)
ROLE_INTRODUCTIONS = {
    "조교": re.compile(
        r"(?:저(?:는|희는)|제가)\s*(?:이\s*수업(?:의)?\s*)?(?:수업\s*)?조교(?:입니다|예요|이고|로)"
        r"|\b(?:I am|I['’]m)\s+(?:a |the |your )?(?:(?:course |teaching )assistant|TA)\b",
        re.I,
    ),
    "학생": re.compile(
        r"(?:저(?:는|희는)|제가)\s*(?:이\s*수업(?:의)?\s*)?(?:수강생|학생)(?:입니다|이에요|이고)"
        r"|\b(?:I am|I['’]m)\s+(?:a |one of the )?student(?:s)?\s+(?:in|taking)\b",
        re.I,
    ),
}


def speaker_turns(media):
    with tempfile.TemporaryDirectory(prefix="speaker-", dir=ROLE_MODELS) as directory:
        wave = f"{directory}/mono.wav"
        subprocess.run([
            str(APP / "Contents/Frameworks/ffmpeg"), "-nostdin", "-v", "error",
            "-i", str(media), "-map", "0:a:0", "-ac", "1", "-ar", "16000",
            "-c:a", "pcm_s16le", wave,
        ], check=True)
        result = subprocess.run([
            str(ENGINE), f"--segmentation.pyannote-model={SEGMENTATION}", f"--embedding.model={EMBEDDING}",
            "--segmentation.pyannote-window-shift-ratio=0.25", "--segmentation.num-threads=2",
            "--embedding.num-threads=2", "--clustering.cluster-threshold=0.65", wave,
        ], text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
    return sorted((round(float(a) * 1000), round(float(b) * 1000), int(s))
                  for a, b, s in TURN.findall(result.stdout))


def matched_speakers(segments, turns):
    first = 0
    for start, end, _ in segments:
        while first < len(turns) and turns[first][1] <= start:
            first += 1
        overlap = Counter()
        for index in range(first, len(turns)):
            left, right, speaker = turns[index]
            if left >= end:
                break
            coverage = max(0, min(right, end) - max(left, start))
            if coverage:
                overlap[speaker] += coverage
        ranks = overlap.most_common(2)
        if ranks and ranks[0][1] >= max(1, (end - start) * 0.4):
            second = ranks[1][1] if len(ranks) > 1 else 0
            if ranks[0][1] > second * 1.25:
                yield ranks[0]
                continue
        yield None, 0


def introduction_roles(text):
    return [role for role, pattern in ROLE_INTRODUCTIONS.items() if pattern.search(text)]


def text_language(text):
    korean = sum("가" <= character <= "힣" for character in text)
    latin = sum(character.isascii() and character.isalpha() for character in text)
    if not (korean or latin):
        return ""
    return "ko" if korean >= latin else "en"


def estimate_roles(segments, turns):
    totals = Counter()
    dialogue = defaultdict(list)
    first_introduction = {}
    cues = []
    for (start, end, text), (speaker, covered) in zip(segments, matched_speakers(segments, turns)):
        evidence = introduction_roles(text)
        hint = evidence[0] if len(evidence) == 1 else ""
        cues.append((start, end, speaker, hint, text_language(text)))
        if speaker is not None:
            if hint:
                first_introduction.setdefault(speaker, totals[speaker])
            totals[speaker] += covered
            dialogue[speaker].append(text)

    roles = {}
    for speaker, lines in dialogue.items():
        matched = introduction_roles(" ".join(lines))
        if len(matched) == 1:
            roles[speaker] = matched[0]

    ranking = totals.most_common(2)
    if ranking:
        leader, length = ranking[0]
        runner_up = ranking[1][1] if len(ranking) > 1 else 0
        dominant = length >= 8000 and length >= sum(totals.values()) * 0.45 and length >= runner_up * 1.5
        # A late self-introduction inside a long cluster may be a quoted line or a merged voice.
        early_intro = first_introduction.get(leader, float("inf")) <= min(8000, length * 0.28)
        if dominant and not early_intro:
            roles[leader] = "강사"

    names = {"0": "참여자"}
    anchors = []
    identifiers = {}
    local_intro = None
    for start, end, speaker, hint, script in cues:
        label = "0"
        if speaker is not None and totals[speaker] >= 1800:
            default_role = roles.get(speaker, "참여자")
            role = hint or default_role
            if hint and hint != default_role:
                local_intro = (speaker, hint, script, end + 8000, end)
            elif local_intro:
                voice, local_role, language, limit, prior_end = local_intro
                if not hint and (speaker, script) == (voice, language) and script and start < limit and start - prior_end < 1500:
                    role = local_role
                    local_intro = (voice, local_role, language, limit, end)
                else:
                    local_intro = None
            label = identifiers.setdefault((speaker, role), str(len(identifiers) + 1))
            names[label] = role
        else:
            local_intro = None
        if anchors and anchors[-1][0] == start:
            continue
        if not anchors or anchors[-1][1] != label:
            anchors.append((start, label))
    return {"anchors": anchors, "names": names, "source": "local_audio"}


def classify(media, segments):
    return estimate_roles(segments, speaker_turns(media))
