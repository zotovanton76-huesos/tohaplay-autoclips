
import os
import subprocess
import shutil
from pathlib import Path

WORK_DIR = Path(os.getenv("WORK_DIR", "work"))
DOWNLOAD_DIR = WORK_DIR / "downloads"
CLIPS_DIR = WORK_DIR / "clips"

VIDEO_EXTENSIONS = {".mp4", ".mkv", ".mov", ".webm"}


def check_dependencies():
    missing = []

    for program in ("ffmpeg", "ffprobe"):
        if shutil.which(program) is None:
            missing.append(program)

    if missing:
        raise RuntimeError(
            "Не найдены программы: " + ", ".join(missing)
        )


def prepare_directories():
    DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
    CLIPS_DIR.mkdir(parents=True, exist_ok=True)


def get_video_duration(video_path):
    result = subprocess.run(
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

    return float(result.stdout.strip())



def download_video(url):
    from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode

    check_dependencies()
    prepare_directories()

    # Очищаем ссылку от пробелов и рекламных параметров
    url = url.strip()
    parts = urlsplit(url)

    clean_query = [
        (key, value)
        for key, value in parse_qsl(parts.query)
        if not key.lower().startswith("utm_")
    ]

    url = urlunsplit((
        parts.scheme,
        parts.netloc,
        parts.path,
        urlencode(clean_query),
        ""
    ))

    output_template = str(DOWNLOAD_DIR / "source.%(ext)s")

    result = subprocess.run(
        [
            "yt-dlp",
            "--no-playlist",
            "--no-warnings",
            "-f", "bv*+ba/b",
            "--merge-output-format", "mp4",
            "-o", output_template,
            url,
        ],
        capture_output=True,
        text=True,
    )

    if result.returncode != 0:
        details = (result.stderr or result.stdout or "Причина не указана")
        raise RuntimeError(
            "Ошибка скачивания YouTube:\n" + details[-4000:]
        )

    files = [
        p for p in DOWNLOAD_DIR.iterdir()
        if p.suffix.lower() in VIDEO_EXTENSIONS
    ]

    if not files:
        raise RuntimeError("Не удалось найти загруженное видео.")

    return max(files, key=lambda p: p.stat().st_mtime)



def make_clip(video_path, start_seconds, duration_seconds, output_name):
    check_dependencies()
    prepare_directories()

    if start_seconds < 0 or duration_seconds < 1:
        raise ValueError("Некорректное время фрагмента.")

    video_duration = get_video_duration(video_path)

    if start_seconds >= video_duration:
        raise ValueError("Начало фрагмента за пределами видео.")

    actual_duration = min(
        duration_seconds,
        video_duration - start_seconds,
    )

    output_path = CLIPS_DIR / f"{output_name}.mp4"

    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-ss", str(start_seconds),
            "-i", str(video_path),
            "-t", str(actual_duration),
            "-vf",
            "scale=1080:1920:force_original_aspect_ratio=increase,"
            "crop=1080:1920",
            "-c:v", "libx264",
            "-preset", "fast",
            "-crf", "23",
            "-c:a", "aac",
            "-b:a", "128k",
            "-movflags", "+faststart",
            str(output_path),
        ],
        check=True,
    )

    return output_path


if __name__ == "__main__":
    print("TohaPlay AutoClips video processor готов.")
