
import subprocess
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit
import shutil


VIDEO_EXTENSIONS = {".mp4", ".mkv", ".mov", ".webm"}


def download_source(url, source_type, output_dir, file_prefix):
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    url = url.strip()

    if source_type in ("youtube", "tiktok", "twitch"):
        if shutil.which("yt-dlp") is None:
            raise RuntimeError("yt-dlp не установлен.")

        template = str(output_dir / f"{file_prefix}.%(ext)s")

        result = subprocess.run(
            [
                "yt-dlp",
                "--no-playlist",
                "-f", "bv*+ba/b",
                "--merge-output-format", "mp4",
                "-o", template,
                url,
            ],
            capture_output=True,
            text=True,
        )

        if result.returncode != 0:
            details = result.stderr or result.stdout
            raise RuntimeError(
                f"Не удалось получить видео из {source_type}:\n"
                f"{(details or 'Причина не указана')[-3000:]}"
            )

    elif source_type == "google_drive":
        try:
            import gdown
        except ImportError:
            raise RuntimeError(
                "Не установлен gdown. Добавь его в requirements.txt."
            )

        target = output_dir / f"{file_prefix}.mp4"

        result = gdown.download(
            url,
            str(target),
            quiet=False,
            fuzzy=True,
        )

        if not result or not target.exists():
            raise RuntimeError(
                "Не удалось скачать файл Google Drive. "
                "Проверь доступ по ссылке."
            )

    elif source_type == "direct":
        parts = urlsplit(url)
        extension = Path(parts.path).suffix.lower()

        if extension not in VIDEO_EXTENSIONS:
            extension = ".mp4"

        target = output_dir / f"{file_prefix}{extension}"

        request = urllib.request.Request(
            url,
            headers={"User-Agent": "Mozilla/5.0"},
        )

        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                content_type = response.headers.get("Content-Type", "")

                if not content_type.startswith("video/") and not parts.path.lower().endswith(tuple(VIDEO_EXTENSIONS)):
                    raise RuntimeError(
                        "Ссылка не ведёт напрямую к видеофайлу."
                    )

                with open(target, "wb") as file:
                    shutil.copyfileobj(response, file)

        except Exception:
            if target.exists():
                target.unlink()
            raise

    else:
        raise ValueError("Неизвестный источник видео.")

    files = [
        p for p in output_dir.glob(f"{file_prefix}.*")
        if p.suffix.lower() in VIDEO_EXTENSIONS
    ]

    if not files:
        raise RuntimeError("Загруженный видеофайл не найден.")

    return max(files, key=lambda p: p.stat().st_mtime)
