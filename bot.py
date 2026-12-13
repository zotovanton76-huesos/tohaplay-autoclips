
import os
import sqlite3
import logging
import asyncio
import uuid

from pathlib import Path
from datetime import datetime, timezone

from telegram import Update, ReplyKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ConversationHandler,
    ContextTypes,
    filters,
)

from campaign_runner import process_campaign
from video_processor import WORK_DIR, VIDEO_EXTENSIONS

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_ID = os.getenv("ADMIN_ID", "").strip()
DB_PATH = os.getenv("DATABASE_PATH", "tohaplay.db")

MAX_UPLOAD_SIZE = 20 * 1024 * 1024

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s: %(message)s",
)

NAME, SOURCE_TYPE, SOURCE, CHANNEL, HASHTAGS, NOTES = range(6)

PROCESS_LOCK = asyncio.Lock()

MENU = ReplyKeyboardMarkup(
    [
        ["➕ Новая кампания", "📁 Мои кампании"],
        ["▶️ Активные кампании", "⏸ Остановить кампанию"],
        ["📊 Статистика", "ℹ️ Помощь"],
    ],
    resize_keyboard=True,
)

SOURCE_MENU = ReplyKeyboardMarkup(
    [
        ["▶️ YouTube", "🎵 TikTok"],
        ["🟣 Twitch", "📁 Google Drive"],
        ["🔗 Прямая MP4-ссылка"],
        ["📤 Загрузить видео в Telegram"],
    ],
    resize_keyboard=True,
    one_time_keyboard=True,
)

SOURCE_NAMES = {
    "youtube": "YouTube",
    "tiktok": "TikTok",
    "twitch": "Twitch",
    "google_drive": "Google Drive",
    "direct": "Прямая MP4-ссылка",
    "telegram_upload": "Загрузка через Telegram",
}


def get_db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con


def init_db():
    with get_db() as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS campaigns (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                source_url TEXT NOT NULL,
                channel TEXT NOT NULL,
                hashtags TEXT DEFAULT '',
                notes TEXT DEFAULT '',
                status TEXT DEFAULT 'draft',
                created_at TEXT NOT NULL,
                source_type TEXT NOT NULL DEFAULT 'youtube'
            )
        """)

        columns = [
            row["name"]
            for row in con.execute(
                "PRAGMA table_info(campaigns)"
            ).fetchall()
        ]

        if "source_type" not in columns:
            con.execute(
                "ALTER TABLE campaigns "
                "ADD COLUMN source_type TEXT NOT NULL DEFAULT 'youtube'"
            )


def is_admin(update):
    return (
        update.effective_user is not None
        and ADMIN_ID.isdigit()
        and str(update.effective_user.id) == ADMIN_ID
    )


async def deny(update):
    await update.effective_message.reply_text(
        "⛔ У тебя нет доступа к панели администратора."
    )


async def start(update, context):
    if not is_admin(update):
        await deny(update)
        return

    await update.message.reply_text(
        "🔥 Добро пожаловать в TohaPlay AutoClips!\n\n"
        "Управляй видеокампаниями прямо здесь.\n\n"
        "Для обработки кампании используй:\n"
        "/process ID",
        reply_markup=MENU,
    )


async def new_campaign(update, context):
    if not is_admin(update):
        await deny(update)
        return ConversationHandler.END

    context.user_data.clear()

    await update.message.reply_text(
        "📌 Введи название новой кампании:",
        reply_markup=MENU,
    )
    return NAME


async def get_name(update, context):
    value = update.message.text.strip()

    if not 2 <= len(value) <= 100:
        await update.message.reply_text(
            "Название должно содержать от 2 до 100 символов."
        )
        return NAME

    context.user_data["name"] = value

    await update.message.reply_text(
        "🎬 Выбери источник исходного видео:",
        reply_markup=SOURCE_MENU,
    )
    return SOURCE_TYPE


async def get_source_type(update, context):
    choices = {
        "▶️ YouTube": "youtube",
        "🎵 TikTok": "tiktok",
        "🟣 Twitch": "twitch",
        "📁 Google Drive": "google_drive",
        "🔗 Прямая MP4-ссылка": "direct",
        "📤 Загрузить видео в Telegram": "telegram_upload",
    }

    value = update.message.text.strip()

    if value not in choices:
        await update.message.reply_text(
            "Выбери источник кнопкой на клавиатуре."
        )
        return SOURCE_TYPE

    context.user_data["source_type"] = choices[value]

    if choices[value] == "telegram_upload":
        await update.message.reply_text(
            "📤 Отправь исходное видео сюда как видео "
            "или как файл MP4.\n\n"
            "Максимальный размер — 20 МБ."
        )
        return SOURCE

    await update.message.reply_text(
        "🔗 Теперь отправь ссылку на видео:"
    )
    return SOURCE


async def get_uploaded_source(update, context):
    message = update.message

    if message.video:
        media = message.video
        original_name = "video.mp4"

    elif message.document:
        media = message.document
        original_name = media.file_name or "video.mp4"

        mime_type = media.mime_type or ""
        extension_check = Path(original_name).suffix.lower()

        if (
            not mime_type.startswith("video/")
            and extension_check not in VIDEO_EXTENSIONS
        ):
            await message.reply_text(
                "Это не похоже на видеофайл. "
                "Отправь видео или MP4."
            )
            return SOURCE

    else:
        await message.reply_text(
            "Отправь видео сообщением или прикрепи видеофайл."
        )
        return SOURCE

    if media.file_size and media.file_size > MAX_UPLOAD_SIZE:
        await message.reply_text(
            "❌ Файл больше 20 МБ.\n"
            "Попробуй отправить видео меньшего размера."
        )
        return SOURCE

    extension = Path(original_name).suffix.lower()

    if extension not in VIDEO_EXTENSIONS:
        extension = ".mp4"

    upload_dir = WORK_DIR / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)

    target = upload_dir / (
        f"upload_{uuid.uuid4().hex}{extension}"
    )

    try:
        telegram_file = await media.get_file()

        await telegram_file.download_to_drive(
            custom_path=str(target)
        )

        if not target.exists() or target.stat().st_size == 0:
            raise RuntimeError("Файл пустой или не сохранился.")

    except Exception:
        logging.exception("Ошибка загрузки видео из Telegram")

        if target.exists():
            target.unlink()

        await message.reply_text(
            "❌ Не удалось загрузить видео. "
            "Попробуй отправить его ещё раз."
        )
        return SOURCE

    context.user_data["source_url"] = str(target)

    await message.reply_text(
        "✅ Видео успешно загружено!\n\n"
        "Теперь укажи канал для упоминания:"
    )

    return CHANNEL


async def get_source(update, context):
    value = update.message.text.strip()

    if not value.startswith(("https://", "http://")):
        await update.message.reply_text(
            "Отправь корректную ссылку, начинающуюся с https://"
        )
        return SOURCE

    context.user_data["source_url"] = value

    await update.message.reply_text(
        "📢 Укажи канал для упоминания:"
    )
    return CHANNEL


async def get_channel(update, context):
    value = update.message.text.strip()

    if not value:
        await update.message.reply_text(
            "Укажи канал для упоминания."
        )
        return CHANNEL

    context.user_data["channel"] = value

    await update.message.reply_text(
        "🏷 Введи обязательные хэштеги.\n"
        "Если их нет, отправь дефис (-)."
    )
    return HASHTAGS


async def get_hashtags(update, context):
    value = update.message.text.strip()

    context.user_data["hashtags"] = (
        "" if value == "-" else value
    )

    await update.message.reply_text(
        "📝 Введи дополнительные правила кампании.\n"
        "Если правил нет, отправь дефис (-)."
    )
    return NOTES


async def get_notes(update, context):
    value = update.message.text.strip()
    data = context.user_data

    with get_db() as con:
        cur = con.execute(
            """
            INSERT INTO campaigns
            (
                name, source_url, source_type, channel,
                hashtags, notes, status, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                data["name"],
                data["source_url"],
                data["source_type"],
                data["channel"],
                data["hashtags"],
                "" if value == "-" else value,
                "draft",
                datetime.now(timezone.utc).isoformat(),
            ),
        )

        campaign_id = cur.lastrowid

    context.user_data.clear()

    await update.message.reply_text(
        f"✅ Кампания #{campaign_id} сохранена!\n\n"
        "Чтобы начать обработку, отправь:\n"
        f"/process {campaign_id}",
        reply_markup=MENU,
    )

    return ConversationHandler.END


async def cancel(update, context):
    context.user_data.clear()

    await update.message.reply_text(
        "Создание кампании отменено.",
        reply_markup=MENU,
    )

    return ConversationHandler.END


async def list_campaigns(update, context):
    if not is_admin(update):
        await deny(update)
        return

    with get_db() as con:
        rows = con.execute(
            "SELECT * FROM campaigns ORDER BY id DESC"
        ).fetchall()

    if not rows:
        await update.message.reply_text("Кампаний пока нет.")
        return

    for row in rows:
        source_type = row["source_type"]

        await update.message.reply_text(
            f"📁 {row['name']}\n"
            f"ID: {row['id']}\n"
            f"Статус: {row['status']}\n"
            f"Источник: {SOURCE_NAMES.get(source_type, source_type)}\n"
            f"Канал: {row['channel']}\n"
            f"Хэштеги: {row['hashtags']}\n\n"
            f"Запуск: /process {row['id']}"
        )


async def active_campaigns(update, context):
    if not is_admin(update):
        await deny(update)
        return

    with get_db() as con:
        rows = con.execute(
            "SELECT id, name FROM campaigns WHERE status='active'"
        ).fetchall()

    if not rows:
        await update.message.reply_text("Активных кампаний нет.")
        return

    result = "\n".join(
        f"#{row['id']} — {row['name']}"
        for row in rows
    )

    await update.message.reply_text(
        "▶️ Активные кампании:\n" + result
    )


async def stop_command(update, context):
    if not is_admin(update):
        await deny(update)
        return

    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text(
            "Формат команды: /stop ID"
        )
        return

    with get_db() as con:
        cur = con.execute(
            """
            UPDATE campaigns
            SET status='paused'
            WHERE id=? AND status IN ('active', 'processing')
            """,
            (int(context.args[0]),),
        )

    await update.message.reply_text(
        "⏸ Кампания остановлена."
        if cur.rowcount
        else "Активная кампания не найдена."
    )


async def stop_campaign(update, context):
    if not is_admin(update):
        await deny(update)
        return

    await update.message.reply_text(
        "Для остановки кампании отправь:\n"
        "/stop ID"
    )


async def process_command(update, context):
    if not is_admin(update):
        await deny(update)
        return

    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text(
            "Формат команды: /process ID\n"
            "Например: /process 1"
        )
        return

    campaign_id = int(context.args[0])

    with get_db() as con:
        campaign = con.execute(
            "SELECT * FROM campaigns WHERE id=?",
            (campaign_id,),
        ).fetchone()

        if campaign is None:
            await update.message.reply_text(
                "Кампания с таким ID не найдена."
            )
            return

        if campaign["status"] == "processing":
            await update.message.reply_text(
                "Эта кампания уже обрабатывается."
            )
            return

        campaign_data = dict(campaign)

    if PROCESS_LOCK.locked():
        await update.message.reply_text(
            "⏳ Уже обрабатывается другая кампания. "
            "Попробуй немного позже."
        )
        return

    async with PROCESS_LOCK:
        with get_db() as con:
            con.execute(
                "UPDATE campaigns SET status='processing' WHERE id=?",
                (campaign_id,),
            )

        await update.message.reply_text(
            f"🎬 Начинаю обработку кампании #{campaign_id}.\n\n"
            f"Источник: {SOURCE_NAMES.get(campaign_data['source_type'])}\n"
            "1. Получаю исходное видео.\n"
            "2. Распознаю речь.\n"
            "3. ИИ ищет интересные моменты.\n"
            "4. Создаю вертикальные ролики.\n\n"
            "Это может занять некоторое время."
        )

        try:
            clips = await asyncio.to_thread(
                process_campaign,
                campaign_data["source_url"],
                campaign_id,
                campaign_data["source_type"],
            )

            if not clips:
                raise RuntimeError(
                    "Подходящие фрагменты не найдены."
                )

            with get_db() as con:
                con.execute(
                    "UPDATE campaigns SET status='review' WHERE id=?",
                    (campaign_id,),
                )

            await update.message.reply_text(
                f"✅ ИИ нашёл {len(clips)} фрагментов!\n"
                "Отправляю ролики на твою проверку."
            )

            for index, clip in enumerate(clips, start=1):
                caption = (
                    f"🎬 Кампания #{campaign_id}\n"
                    f"Клип {index}/{len(clips)}\n"
                    f"Время: {clip['start']:.1f}–{clip['end']:.1f} сек.\n\n"
                    f"Почему выбран: {clip['reason']}\n"
                    f"Идея начала: {clip['hook']}"
                )

                try:
                    with open(clip["path"], "rb") as video:
                        await update.effective_message.reply_video(
                            video=video,
                            caption=caption[:1000],
                            supports_streaming=True,
                        )

                except Exception:
                    logging.exception(
                        "Не удалось отправить клип %s",
                        clip["path"],
                    )

                    await update.message.reply_text(
                        f"⚠️ Не удалось отправить клип №{index}. "
                        "Возможно, файл слишком большой."
                    )

            await update.message.reply_text(
                "🏁 Обработка завершена.\n"
                "Проверь ролики перед публикацией."
            )

        except Exception as error:
            logging.exception("Ошибка обработки кампании")

            with get_db() as con:
                con.execute(
                    "UPDATE campaigns SET status='failed' WHERE id=?",
                    (campaign_id,),
                )

            await update.message.reply_text(
                "❌ Не удалось обработать видео.\n"
                f"Причина: {str(error)[:700]}\n\n"
                "Подробности: Railway → Deployments → Logs."
            )


async def statistics(update, context):
    if not is_admin(update):
        await deny(update)
        return

    with get_db() as con:
        total = con.execute(
            "SELECT COUNT(*) FROM campaigns"
        ).fetchone()[0]

        active = con.execute(
            "SELECT COUNT(*) FROM campaigns WHERE status='active'"
        ).fetchone()[0]

        drafts = con.execute(
            "SELECT COUNT(*) FROM campaigns WHERE status='draft'"
        ).fetchone()[0]

        review = con.execute(
            "SELECT COUNT(*) FROM campaigns WHERE status='review'"
        ).fetchone()[0]

        failed = con.execute(
            "SELECT COUNT(*) FROM campaigns WHERE status='failed'"
        ).fetchone()[0]

    await update.message.reply_text(
        "📊 Статистика TohaPlay AutoClips\n\n"
        f"Всего кампаний: {total}\n"
        f"Активных: {active}\n"
        f"Черновиков: {drafts}\n"
        f"На проверке: {review}\n"
        f"Ошибок: {failed}",
        reply_markup=MENU,
    )


async def help_command(update, context):
    if not is_admin(update):
        await deny(update)
        return

    await update.message.reply_text(
        "ℹ️ TohaPlay AutoClips\n\n"
        "/start — главное меню\n"
        "/cancel — отменить создание кампании\n"
        "/process ID — обработать видео\n"
        "/stop ID — остановить кампанию\n\n"
        "Можно отправить видео прямо в Telegram "
        "при создании кампании.\n"
        "После обработки бот отправит ролики "
        "в Telegram для проверки.",
        reply_markup=MENU,
    )


def main():
    if not BOT_TOKEN:
        raise RuntimeError("Не задан BOT_TOKEN")

    if not ADMIN_ID.isdigit():
        raise RuntimeError("Не задан корректный ADMIN_ID")

    init_db()

    app = Application.builder().token(BOT_TOKEN).build()

    conversation = ConversationHandler(
        entry_points=[
            MessageHandler(
                filters.Regex("^➕ Новая кампания$"),
                new_campaign,
            )
        ],
        states={
            NAME: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    get_name,
                )
            ],
            SOURCE_TYPE: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    get_source_type,
                )
            ],
            SOURCE: [
                MessageHandler(
                    filters.VIDEO | filters.Document.ALL,
                    get_uploaded_source,
                ),
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    get_source,
                ),
            ],
            CHANNEL: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    get_channel,
                )
            ],
            HASHTAGS: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    get_hashtags,
                )
            ],
            NOTES: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    get_notes,
                )
            ],
        },
        fallbacks=[
            CommandHandler("cancel", cancel),
        ],
        allow_reentry=True,
    )

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("cancel", cancel))
    app.add_handler(CommandHandler("stop", stop_command))
    app.add_handler(CommandHandler("process", process_command))
    app.add_handler(conversation)

    app.add_handler(
        MessageHandler(
            filters.Regex("^📁 Мои кампании$"),
            list_campaigns,
        )
    )

    app.add_handler(
        MessageHandler(
            filters.Regex("^▶️ Активные кампании$"),
            active_campaigns,
        )
    )

    app.add_handler(
        MessageHandler(
            filters.Regex("^⏸ Остановить кампанию$"),
            stop_campaign,
        )
    )

    app.add_handler(
        MessageHandler(
            filters.Regex("^📊 Статистика$"),
            statistics,
        )
    )

    app.add_handler(
        MessageHandler(
            filters.Regex("^ℹ️ Помощь$"),
            help_command,
        )
    )

    logging.info("TohaPlay AutoClips запущен")

    app.run_polling(
        allowed_updates=Update.ALL_TYPES
    )


if __name__ == "__main__":
    main()
