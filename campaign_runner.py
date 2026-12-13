
from pathlib import Path

from video_processor import download_video, make_clip
from ai_highlights import find_highlights


def process_campaign(source_url, campaign_id):
    """
    Скачивает видео, ищет интересные моменты
    и создаёт вертикальные ролики.
    """

    video_path = download_video(source_url)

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
