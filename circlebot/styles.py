import sqlite3
from contextlib import closing
from pathlib import Path

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message


OPTIONS = {
    "font": {"sans": "Без засечек", "serif": "С засечками", "mono": "Моноширинный"},
    "color": {"white": "Белый", "yellow": "Жёлтый", "cyan": "Голубой"},
    "position": {"top": "Сверху", "center": "По центру", "bottom": "Снизу",
                 "left": "У левого края", "right": "У правого края"},
    "emoji": {"on": "Эмодзи вкл.", "off": "Эмодзи выкл."},
}
DEFAULTS = {"font": "sans", "color": "white", "position": "bottom", "emoji": True}
MENU = "Оформление субтитров\nВыберите шрифт, цвет и положение текста. Галочка отмечает ваш выбор."


class StyleSettings:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS choices (user_id INTEGER, setting TEXT, value TEXT, "
                       "PRIMARY KEY (user_id, setting))")

    def get(self, user_id: int) -> dict:
        result = DEFAULTS.copy()
        with closing(sqlite3.connect(self.path)) as db:
            for key, value in db.execute("SELECT setting, value FROM choices WHERE user_id=?", (user_id,)):
                if value in OPTIONS.get(key, {}):
                    result[key] = (value == "on") if key == "emoji" else value
        return result

    def set(self, user_id: int, key: str, value: str):
        if value not in OPTIONS.get(key, {}):
            raise ValueError("Недоступная настройка")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO choices VALUES (?, ?, ?) ON CONFLICT(user_id, setting) "
                       "DO UPDATE SET value=excluded.value", (user_id, key, value))


def keyboard(style):
    rows = []
    for key, choices in OPTIONS.items():
        current = style[key]
        if key == "emoji":
            current = "on" if current else "off"
        buttons = [
            InlineKeyboardButton(text=("✓ " if current == value else "") + label,
                                 callback_data=f"style:{key}:{value}")
            for value, label in choices.items()
        ]
        rows.extend(buttons[i:i + 3] for i in range(0, len(buttons), 3))
    return InlineKeyboardMarkup(inline_keyboard=rows)


def style_router(settings, config):
    router = Router()

    def permitted(user_id, message):
        return (isinstance(message, Message) and message.chat.type == "private"
                and message.chat.id == user_id and (not config.allowed_users or user_id in config.allowed_users))

    @router.message(Command("style", "settings"))
    async def open_menu(message: Message):
        if message.from_user and permitted(message.from_user.id, message):
            await message.answer(MENU, reply_markup=keyboard(settings.get(message.from_user.id)))

    @router.callback_query(F.data.startswith("style:"))
    async def select(query: CallbackQuery):
        user_id = query.from_user.id
        if not permitted(user_id, query.message):
            await query.answer("Меню доступно в личном чате с ботом.")
            return
        items = query.data.split(":")
        if len(items) != 3 or items[2] not in OPTIONS.get(items[1], {}):
            await query.answer("Откройте меню заново через /style.")
            return
        _, key, value = items
        settings.set(user_id, key, value)
        markup = keyboard(settings.get(user_id))
        await query.answer("Сохранено")
        if query.message.reply_markup != markup:
            await query.message.edit_reply_markup(reply_markup=markup)

    return router
