from pyrogram import Client, filters
from services.instagram.instagram_downloader import InstagramDownloader
from services.downloader import is_instagram_url
from services.utils.sanitize import sanitize_filename
from services.utils.video_meta import probe_video_metadata
from handlers.base import (
    ignores_links_in_groups,
    thread_target,
    DownloadInProgress,
    RateLimited,
    rate_limit_message,
    download_slot,
    safe_delete,
    cleanup_files,
    user_key_for,
    report_error,
    extract_platform_urls,
)
import os, time, uuid, logging

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DOWNLOADS_DIR = os.path.join(PROJECT_ROOT, "downloads")
os.makedirs(DOWNLOADS_DIR, exist_ok=True)
active_downloads = set()

MAX_FILE_SIZE = 50 * 1024 * 1024


def register(app: Client, db=None):
    @app.on_message(filters.regex(r'https?://(www\.)?(instagram\.com/(reel|p|tv)/|instagr\.am/)') & (filters.group | filters.private))
    async def instagram_handler(client, message):
        if ignores_links_in_groups(db, message):
            return
        urls, total_found = extract_platform_urls(message.text, is_instagram_url)
        if not urls:
            return await message.reply("❌ Не найдена ссылка Instagram.")

        try:
            async with download_slot(active_downloads, user_key_for(message)):
                if total_found > len(urls):
                    await message.reply(f"⚠️ Нашёл {total_found} ссылок, обрабатываю первые {len(urls)}.")

                any_success = False
                for url in urls:
                    ok = await _download_and_send(client, message, db, url)
                    any_success = any_success or ok

                if any_success:
                    await safe_delete(message)
        except DownloadInProgress:
            await message.reply("⏳ Подожди, уже идет другая загрузка.")
        except RateLimited as e:
            await message.reply(rate_limit_message(e))


async def _download_and_send(client, message, db, url) -> bool:
    """Downloads and sends a single Instagram link. Returns True on success.
    Does not touch `message` itself — the caller may be processing several
    URLs against the same source message."""
    result_path = None
    status_msg = None
    success = False
    filename = os.path.join(DOWNLOADS_DIR, f"{uuid.uuid4()}.mp4")

    try:
        status_msg = await message.reply("⏳ Загружаю Instagram Reels...")
        downloader = InstagramDownloader(url)
        result_path = await downloader.download(filename)

        safe_name = sanitize_filename(downloader.title)
        ext = os.path.splitext(result_path)[1] or ".mp4"
        new_path = os.path.join(DOWNLOADS_DIR, f"{safe_name}{ext}")
        if os.path.exists(new_path):
            new_path = os.path.join(DOWNLOADS_DIR, f"{safe_name}_{int(time.time())}{ext}")
        try:
            os.rename(result_path, new_path)
            result_path = new_path
        except Exception:
            pass

        # yt-dlp не всегда знает точный размер Instagram-видео заранее,
        # поэтому лимит в 50 МБ проверяем по факту скачанного файла
        try:
            actual_size = os.path.getsize(result_path) if result_path else 0
        except OSError:
            actual_size = 0

        if actual_size > MAX_FILE_SIZE:
            try:
                await status_msg.edit_text("❌ Видео больше 50 МБ — Telegram не позволяет ботам отправлять такие файлы.")
            except Exception:
                pass
            return False

        try:
            # Send without supports_streaming to avoid player trying to stream
            await client.send_video(
                message.chat.id, result_path,
                **probe_video_metadata(result_path),
                **thread_target(message),
            )
        except Exception as e:
            logging.error(f"[Instagram] send_video failed: {e}")
            try:
                await status_msg.edit_text("❌ Ошибка при отправке Instagram-видео.")
            except Exception:
                pass
            await report_error(client, "instagram", url, message.from_user, e, db, message=message)
            return False

        success = True

        if db and message.from_user:
            db.register_user(message.from_user.id, message.from_user.username, message.from_user.first_name)
            db.log_download(message.from_user.id, 'instagram', url)

    except ValueError as e:
        logging.warning(f"[Instagram] ValueError: {e}")
        try:
            await message.reply(f"❌ {e}")
        except Exception:
            pass
        await report_error(client, "instagram", url, message.from_user, e, db, message=message)
    except Exception as e:
        logging.exception("[Instagram] Упала загрузка")
        try:
            await message.reply("❌ Ошибка при скачивании Instagram-видео.")
        except Exception:
            pass
        await report_error(client, "instagram", url, message.from_user, e, db, message=message)
    finally:
        # Only clear the status message on success — on failure it now holds
        # the error text, and deleting it would leave the user with no
        # explanation at all.
        if success:
            await safe_delete(status_msg)
        cleanup_files(result_path, filename)

    return success
