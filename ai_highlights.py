
import os
import json
import subprocess
import tempfile
from pathlib import Path

from openai import OpenAI

WORK_DIR = Path(os.getenv("WORK_DIR", "work"))
AUDIO_CHUNK_SECONDS = 480

client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

TEXT_MODEL = os.getenv("OPENAI_TEXT_MODEL", "gpt-4.1-mini")


def extract_audio_chunks(video_path):
    """
    Извлекает звук частями по 8 минут.
    Это позволяет не отправлять слишком большие файлы.
    """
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
    """
    Распознаёт речь и сохраняет временные отметки.
    """
    if not os.getenv("OPENAI_API_KEY"):
        raise RuntimeError("Не задан OPENAI_API_KEY в Railway.")

    temp_dir, chunks = extract_audio_chunks(video_path)

    transcript_segments = []

    try:
        for index, audio_file in enumerate(chunks):
            offset = index * AUDIO_CHUNK_SECONDS

            with open(audio_file, "rb") as audio:
                result = client.audio.transcriptions.create(
                    model="whisper-1",
                    file=audio,
                    response_format="verbose_json",
                    timestamp_granularities=["segment"],
                )

            for segment in result.segments:
                transcript_segments.append({
                    "start": round(
                        offset + segment.start, 2
                    ),
                    "end": round(
                        offset + segment.end, 2
                    ),
                    "text": segment.text.strip(),
                })

    finally:
        temp_dir.cleanup()

    if not transcript_segments:
        raise RuntimeError("Не удалось распознать речь.")

    return transcript_segments


def find_highlights(video_path, max_clips=10):
    """
    Анализирует расшифровку и ищет лучшие моменты.
    """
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

    # Не рассматриваем последние 10% видео.
    safe_limit = video_duration * 0.90

    safe_segments = [
        segment for segment in segments
        if segment["start"] < safe_limit
    ]

    transcript = "\n".join(
        f"[{s['start']:.1f}-{s['end']:.1f}] {s['text']}"
        for s in safe_segments
    )

    if not transcript.strip():
        raise RuntimeError("Нет текста для анализа.")

    prompt = f"""
Ты профессиональный редактор коротких вирусных роликов TikTok.

Найди до {max_clips} самых интересных фрагментов видео.

Ищи:
- сильные эмоции и реакции;
- неожиданные ситуации;
- страшные и смешные моменты;
- напряжение и интригу;
- яркие фразы;
- моменты, из которых можно сделать цепляющий ролик.

Правила:
- Каждый фрагмент должен длиться от 20 до 55 секунд.
- Не выбирай фрагменты после отметки {safe_limit:.1f} секунд.
- Не раскрывай концовку и главные развязки.
- Не придумывай события, которых нет в расшифровке.
- Начало фрагмента должно быть интересным.
- Выбирай разные моменты, не повторяй один эпизод.

Расшифровка с временными отметками:
{transcript}

Верни только JSON такого вида:

{{
  "highlights": [
    {{
      "start": 120.0,
      "end": 155.0,
      "reason": "Почему момент интересный",
      "hook": "Идея цепляющего начала"
    }}
  ]
}}
"""

    response = client.responses.create(
        model=TEXT_MODEL,
        input=prompt,
    )

    answer = response.output_text.strip()

    if answer.startswith("```"):
        answer = answer.replace("```json", "", 1)
        answer = answer.replace("```", "").strip()

    data = json.loads(answer)

    highlights = []

    for item in data.get("highlights", []):
        start = float(item["start"])
        end = float(item["end"])

        if (
            start >= 0
            and end > start
            and end - start >= 20
            and end - start <= 55
            and end <= safe_limit
        ):
            highlights.append({
                "start": start,
                "end": end,
                "duration": round(end - start, 1),
                "reason": str(item.get("reason", "")),
                "hook": str(item.get("hook", "")),
            })

    return highlights


if __name__ == "__main__":
    print("Модуль ИИ TohaPlay AutoClips готов.")
