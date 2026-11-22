import asyncio
import logging
import traceback
from pathlib import Path

from aiogram import Bot, Dispatcher, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.types import FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup, Message, WebAppInfo, ReplyParameters
from .render import render_note
from .styles import StyleSettings, style_router

MAX_BYTES = 20 * 1024 * 1024
log = logging.getLogger(__name__)


def make_player_button(public_url, media_id):
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="▶ Смотреть с субтитрами", web_app=WebAppInfo(url=f"{public_url}/#media_id={media_id}"))
    ]])


def create_dispatcher(config, store, transcriber, origin=None):
    if origin is None:
        from types import SimpleNamespace
        origin = SimpleNamespace(url=config.public_url)
    router = Router()
    processing = asyncio.Semaphore(1)
    queued_users = set()
    native = getattr(config, "output_mode", "video_note") == "video_note"
    settings = StyleSettings(store.root / "styles.sqlite3") if native else None

    def allowed(message):
        return message.chat.type == "private" and message.from_user and (
            not config.allowed_users or message.from_user.id in config.allowed_users
        )

    @router.message(Command("start", "help"))
    async def start(message: Message):
        if not allowed(message):
            return
        if native:
            await message.answer(
                "Пришлите кружочек — верну его с субтитрами. /style открывает выбор шрифта, цвета, позиции и эмодзи. "
                "Смотреть можно прямо в чате и пересылать в канал.\n\n"
                "Субтитры встроены в изображение: на паузе текст остаётся на кадре. "
                f"Записи хранятся {config.retention_hours:g} ч. /latest — последний результат, /delete — удалить записи с сервера."
            )
            return
        await message.answer(
            "Пришлите записанный кружочек. Я распознаю речь и пришлю кнопку плеера.\n\n"
            "Нажмите на круг в плеере: под ним появятся субтитры. "
            "На паузе и после окончания они исчезнут.\n\n"
            f"Запись и текст хранятся {config.retention_hours:g} ч. Команда /delete удалит ваши записи. "
            "Распознавание выполняется локально на сервере."
        )

    @router.message(Command("delete"))
    async def delete(message: Message):
        if not allowed(message):
            return
        if message.from_user.id in queued_users:
            await message.answer("Дождитесь окончания обработки и повторите /delete.")
            return
        for folder in list(store.root.iterdir()):
            if folder.is_dir():
                metadata = store.get(folder.name)
                if metadata and metadata["owner"] == message.from_user.id:
                    store.delete(folder.name)
        await message.answer("Ваши сохранённые записи и субтитры удалены с сервера.")

    def player_button(media_id):
        return make_player_button(origin.url, media_id)

    @router.message(Command("latest"))
    async def latest(message: Message):
        if not allowed(message):
            return
        if not native and not origin.url:
            await message.answer("Субтитры сохраняются, но публичный HTTPS-адрес плеера ещё настраивается.")
            return
        records = []
        for folder in store.root.iterdir():
            if folder.is_dir():
                item = store.get(folder.name)
                if item and item["owner"] == message.from_user.id:
                    records.append((item["created"], folder.name))
        if not records:
            await message.answer("Пока нет сохранённых записей. Пришлите кружочек.")
            return
        media_id = max(records)[1]
        if native:
            if user_id := message.from_user.id:
                if user_id in queued_users:
                    await message.answer("Дождитесь окончания обработки текущего кружочка.")
                    return
                queued_users.add(user_id)
                try:
                    async with processing:
                        metadata = store.get(media_id)
                        path, duration = await asyncio.to_thread(render_note, store.directory(media_id), metadata["segments"], settings.get(user_id))
                        await message.answer_video_note(FSInputFile(path), duration=duration, length=512)
                finally:
                    queued_users.discard(user_id)
            return
        reply = await message.answer("Ваш последний кружочек с субтитрами:", reply_markup=player_button(media_id))
        store.remember_reply(media_id, reply.chat.id, reply.message_id)

    @router.message(F.video_note)
    async def video_note(message: Message, bot: Bot):
        if not allowed(message):
            return
        note = message.video_note
        if note.duration > 60 or (note.file_size or 0) > MAX_BYTES:
            await message.answer("Пришлите кружочек до 60 секунд и размером не более 20 МБ.")
            return
        user = message.from_user.id
        if user in queued_users or len(queued_users) >= 4:
            await message.answer("Уже обрабатываю запись. Попробуйте чуть позже.")
            return
        queued_users.add(user)
        status = None
        media_id = None
        saved = False
        try:
            status = await message.answer("Распознаю речь… Это может занять немного времени.")
            async with processing:
                media_id, folder = store.create()
                file = await bot.get_file(note.file_id)
                if (file.file_size or 0) > MAX_BYTES:
                    raise ValueError("File too large")
                path = folder / "video.mp4"
                await bot.download_file(file.file_path, destination=path, timeout=90)
                if path.stat().st_size > MAX_BYTES:
                    raise ValueError("File too large")
                cues, language = await asyncio.to_thread(transcriber.transcribe, path)
                if not cues:
                    await status.edit_text("Не удалось найти речь. Пришлите кружочек с разборчивым звуком.")
                    return
                store.save(media_id, owner=user, segments=cues, language=language)
                saved = True
                if native:
                    await status.edit_text("Добавляю субтитры в кружочек…")
                    output, duration = await asyncio.to_thread(render_note, folder, cues, settings.get(user))
                    await message.answer_video_note(
                        FSInputFile(output), duration=duration, length=512,
                        reply_parameters=ReplyParameters(message_id=message.message_id),
                    )
                    await status.delete()
                elif origin.url:
                    store.remember_reply(media_id, status.chat.id, status.message_id)
                    await status.edit_text(
                        "Готово. Откройте плеер и нажмите на кружочек.\n"
                        "Субтитры видны только во время воспроизведения.", reply_markup=player_button(media_id),
                    )
                else:
                    store.remember_reply(media_id, status.chat.id, status.message_id)
                    await status.edit_text(
                        "Субтитры готовы и сохранены. Публичный HTTPS-адрес плеера ещё настраивается. "
                        "После подключения используйте /latest — повторно отправлять запись не нужно."
                    )
                log.info("Video processed: %.1f seconds, %d cues, language=%s", note.duration, len(cues), language)
        except Exception as exc:
            # Exception strings can include Telegram file URLs containing the bot token.
            frames = traceback.extract_tb(exc.__traceback__)
            location = " > ".join(f"{Path(f.filename).name}:{f.lineno}:{f.name}" for f in frames[-6:])
            log.error("Processing failed (%s) at %s", type(exc).__name__, location)
            if status:
                try:
                    await status.edit_text("Не получилось обработать запись. Попробуйте ещё раз немного позже.")
                except TelegramAPIError:
                    pass
        finally:
            queued_users.discard(user)
            if media_id and not saved:
                store.delete(media_id)

    @router.message()
    async def fallback(message: Message):
        if allowed(message):
            await message.answer("Пришлите именно видеосообщение-кружочек. Справка: /help")

    dispatcher = Dispatcher()
    if native:
        dispatcher.include_router(style_router(settings, config))
    dispatcher.include_router(router)
    return dispatcher
