
from pathlib import Path

from video_processor import WORK_DIR, make_clip
from source_downloader import download_source
from ai_highlights import find_highlights


def process_campaign(source_url, campaign_id, source_type="youtube"):
    """
    Получает исходное видео, ищет интересные моменты
    и создаёт вертикальные ролики.
    """

    if source_type == "telegram_upload":
        video_path = Path(source_url)

        if not video_path.exists():
            raise RuntimeError(
                "Загруженный файл не найден. "
                "Отправь видео в кампанию заново."
            )
    else:
        video_path = download_source(
            source_url,
            source_type,
            WORK_DIR / "downloads",
            f"campaign_{campaign_id}_source",
        )

    highlights = find_highlights(
        video_path,
        max_clips=10,
    )

    if not highlights:
        raise RuntimeError(
            "ИИ не нашёл подходящих интересных моментов."
        )

    results = []

    for index, item in enumerate(highlights, start=1):
        output_name = f"campaign_{campaign_id}_{index}"

        clip_path = make_clip(
            video_path,
            item["start"],
            item["duration"],
            output_name,
        )

        results.append({
            "path": str(clip_path),
            "start": item["start"],
            "end": item["end"],
            "reason": item["reason"],
            "hook": item["hook"],
        })

    return results
