
import os
import re
import subprocess
import tempfile
from pathlib import Path

from faster_whisper import WhisperModel

WORK_DIR = Path(os.getenv("WORK_DIR", "work"))
AUDIO_CHUNK_SECONDS = 480

WHISPER_MODEL = os.getenv("WHISPER_MODEL", "small")

_model = None


def get_model():
    global _model

    if _model is None:
        print(f"Загружаю бесплатную модель Whisper: {WHISPER_MODEL}")

        _model = WhisperModel(
            WHISPER_MODEL,
            device="cpu",
            compute_type="int8",
        )

    return _model


def extract_audio_chunks(video_path):
    WORK_DIR.mkdir(parents=True, exist_ok=True)

    temp_dir = tempfile.TemporaryDirectory()

    output_pattern = str(
        Path(temp_dir.name) / "audio_%03d.mp3"
    )

    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-i", str(video_path),
            "-vn",
            "-ac", "1",
            "-ar", "16000",
            "-b:a", "64k",
            "-f", "segment",
            "-segment_time", str(AUDIO_CHUNK_SECONDS),
            "-reset_timestamps", "1",
            output_pattern,
        ],
        check=True,
        capture_output=True,
    )

    chunks = sorted(
        Path(temp_dir.name).glob("audio_*.mp3")
    )

    if not chunks:
        temp_dir.cleanup()
        raise RuntimeError("Не удалось извлечь звук из видео.")

    return temp_dir, chunks


def transcribe_video(video_path):
    print("Начинаю бесплатное распознавание речи...")

    model = get_model()

    temp_dir, chunks = extract_audio_chunks(video_path)

    transcript_segments = []

    try:
        for index, audio_file in enumerate(chunks):
            offset = index * AUDIO_CHUNK_SECONDS

            print(
                f"Распознаю аудиофрагмент {index + 1}/{len(chunks)}..."
            )

            segments, info = model.transcribe(
                str(audio_file),
                language="ru",
                beam_size=5,
                vad_filter=True,
            )

            for segment in segments:
                text = segment.text.strip()

                if text:
                    transcript_segments.append({
                        "start": round(offset + segment.start, 2),
                        "end": round(offset + segment.end, 2),
                        "text": text,
                    })

    finally:
        temp_dir.cleanup()

    if not transcript_segments:
        raise RuntimeError(
            "Whisper не распознал речь в видео."
        )

    print(
        f"Распознано фрагментов речи: {len(transcript_segments)}"
    )

    return transcript_segments


KEYWORDS = {
    "эмоции": [
        "боже", "капец", "офигеть", "жесть", "ужас",
        "страшно", "страшный", "страшная", "страшное",
        "невероятно", "шок", "шокирован", "кошмар",
        "обалдеть", "ого", "вау", "не может быть",
    ],
    "реакции": [
        "ах", "ой", "ааа", "кричи", "кричать",
        "испугался", "испугалась", "испугались",
        "смеюсь", "смешно", "ха-ха", "хаха",
        "ржу", "угар", "неожиданно",
    ],
    "интрига": [
        "что это", "кто там", "что происходит",
        "подожди", "смотрите", "внимание",
        "вдруг", "внезапно", "непонятно",
        "никогда", "первый раз", "секунду",
    ],
    "сильные фразы": [
        "я не верю", "это конец", "мы пропали",
        "это невозможно", "я в шоке",
        "что за", "ты видел", "вы видели",
    ],
}


def score_text(text):
    normalized = text.lower()
    score = 0
    reasons = []

    for category, words in KEYWORDS.items():
        if any(word in normalized for word in words):
            score += 3
            reasons.append(category)

    if "!" in text:
        score += 2
        reasons.append("восклицание")

    if "?" in text:
        score += 1
        reasons.append("вопрос")

    if re.search(r"\b(ах|ой|аа+|ого|вау)\b", normalized):
        score += 2
        reasons.append("эмоциональная реакция")

    word_count = len(normalized.split())

    if word_count >= 8:
        score += 1

    return score, reasons


def find_highlights(video_path, max_clips=10):
    segments = transcribe_video(video_path)

    duration_result = subprocess.run(
        [
            "ffprobe",
            "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            str(video_path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )

    video_duration = float(duration_result.stdout.strip())

    safe_limit = video_duration * 0.90

    candidates = []

    for segment in segments:
        start = max(0, segment["start"] - 5)
        end = min(start + 35, safe_limit)

        if end - start < 20:
            continue

        window_segments = [
            item for item in segments
            if item["start"] < end
            and item["end"] > start
        ]

        if not window_segments:
            continue

        text = " ".join(
            item["text"] for item in window_segments
        )

        score, reasons = score_text(text)

        # Небольшой бонус за содержательные фрагменты.
        word_count = len(text.split())

        if word_count >= 20:
            score += 2

        if word_count >= 40:
            score += 1

        candidates.append({
            "start": round(start, 1),
            "end": round(end, 1),
            "duration": round(end - start, 1),
            "score": score,
            "reason": (
                ", ".join(reasons)
                if reasons
                else "Интересный фрагмент речи"
            ),
            "hook": (
                text[:120] + "..."
                if len(text) > 120
                else text
            ),
        })

    if not candidates:
        raise RuntimeError(
            "Не удалось подобрать фрагменты для нарезки."
        )

    candidates.sort(
        key=lambda item: item["score"],
        reverse=True,
    )

    highlights = []

    for candidate in candidates:
        overlaps = False

        for chosen in highlights:
            overlap_start = max(
                candidate["start"],
                chosen["start"],
            )

            overlap_end = min(
                candidate["end"],
                chosen["end"],
            )

            overlap = max(0, overlap_end - overlap_start)

            shorter_duration = min(
                candidate["duration"],
                chosen["duration"],
            )

            if shorter_duration and overlap / shorter_duration > 0.5:
                overlaps = True
                break

        if not overlaps:
            highlights.append({
                "start": candidate["start"],
                "end": candidate["end"],
                "duration": candidate["duration"],
                "reason": candidate["reason"],
                "hook": candidate["hook"],
            })

        if len(highlights) >= max_clips:
            break

    if not highlights:
        raise RuntimeError(
            "Не удалось найти неповторяющиеся фрагменты."
        )

    print(f"Найдено интересных фрагментов: {len(highlights)}")

    return highlights


if __name__ == "__main__":
    print("Бесплатный анализатор TohaPlay AutoClips готов.")

