import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import EditMessageText

from circlebot.store import Store
from circlebot.tunnel import PublicOrigin, refresh_players, tunnel_origin


@pytest.mark.parametrize("line", [
    "sample-123.app.lhr.life tunneled with tls termination, https://sample-123.app.lhr.life",
    "sample-123.app.lhr.life tunneled with tls termination, https://sample-123.app.lhr.life\r\n",
])
def test_tunnel_parser_accepts_tls_announcement(line):
    assert tunnel_origin(line) == "https://sample-123.app.lhr.life"


@pytest.mark.parametrize("line", [
    "https://sample-123.app.lhr.life",
    "Visit our dashboard https://sample-123.app.lhr.life",
    "tunneled with tls termination, https://thirdparty.example",
    "tunneled with tls termination, http://sample-123.app.lhr.life",
    "tunneled with tls termination, https://sample-123.app.lhr.life.attacker.example",
    "tunneled with tls termination, https://sample-123.app.lhr.life@attacker.example",
    "tunneled with tls termination, https://sample-123.app.lhr.life:443",
    "tunneled with tls termination, https://sample-123.app.lhr.life/path",
    "tunneled with tls termination, https://sample-123.app.lhr.life?next=other",
    "tunneled with tls termination, https://sample-123.app.lhr.life#fragment",
    "tunneled with tls termination, https://evil.app.lhr.life.example/",
    "", "Permission denied (publickey).",
])
def test_tunnel_parser_rejects_unrelated_or_foreign_origins(line):
    assert tunnel_origin(line) is None


def save_record(store, owner=123):
    media_id, folder = store.create()
    (folder / "video.mp4").write_bytes(b"test-media")
    store.save(media_id, owner=owner, segments=[{"start": 0, "end": 1, "text": "Тест"}], language="ru")
    return media_id, folder


def expire(folder):
    path = folder / "metadata.json"
    value = json.loads(path.read_text())
    value["created"] = time.time() - 7200
    path.write_text(json.dumps(value))


def test_remember_reply_preserves_created_and_last_ten_unique_replies(tmp_path):
    store = Store(tmp_path, retention_hours=1)
    media_id, _ = save_record(store)
    before = store.get(media_id)
    for number in range(15):
        store.remember_reply(media_id, chat_id=123, message_id=number)
    store.remember_reply(media_id, chat_id=123, message_id=14)
    after = store.get(media_id)
    assert after["created"] == before["created"]
    assert after["owner"] == before["owner"]
    assert after["segments"] == before["segments"]
    assert after["language"] == before["language"]
    assert after["replies"] == [{"chat_id": 123, "message_id": value} for value in range(5, 15)]


def test_remember_reply_does_not_resurrect_expired_record(tmp_path):
    store = Store(tmp_path, retention_hours=1)
    media_id, folder = save_record(store)
    expire(folder)
    original = (folder / "metadata.json").read_bytes()
    store.remember_reply(media_id, 123, 999)
    assert store.get(media_id) is None
    assert (folder / "metadata.json").read_bytes() == original


async def test_refresh_updates_saved_replies_with_new_origin_and_media_id(tmp_path):
    store = Store(tmp_path, retention_hours=1)
    first_id, _ = save_record(store)
    second_id, _ = save_record(store, owner=456)
    store.remember_reply(first_id, 123, 10)
    store.remember_reply(first_id, 123, 11)
    store.remember_reply(second_id, 456, 20)
    bot = SimpleNamespace(edit_message_text=AsyncMock())
    origin = PublicOrigin("https://new-address.app.lhr.life")
    await refresh_players(bot, store, origin)
    calls = bot.edit_message_text.await_args_list
    assert len(calls) == 3
    expected = {(123, 10): first_id, (123, 11): first_id, (456, 20): second_id}
    for call in calls:
        args = call.kwargs
        media_id = expected[(args["chat_id"], args["message_id"])]
        keyboard = args["reply_markup"].inline_keyboard
        assert len(keyboard) == len(keyboard[0]) == 1
        assert keyboard[0][0].web_app.url == f"{origin.url}/#media_id={media_id}"
        assert "Субтитры" in args["text"]


async def test_refresh_skips_expired_missing_and_unrelated_records(tmp_path):
    store = Store(tmp_path, retention_hours=1)
    expired_id, expired_folder = save_record(store)
    store.remember_reply(expired_id, 123, 10)
    expire(expired_folder)
    missing_id, missing_folder = save_record(store)
    store.remember_reply(missing_id, 123, 11)
    (missing_folder / "video.mp4").unlink()
    (tmp_path / "unrelated-folder").mkdir()
    (tmp_path / "unrelated-file").write_text("keep")
    bot = SimpleNamespace(edit_message_text=AsyncMock())
    await refresh_players(bot, store, PublicOrigin("https://new-address.app.lhr.life"))
    bot.edit_message_text.assert_not_awaited()


async def test_refresh_recovers_and_remembers_untracked_reply_once(tmp_path):
    store = Store(tmp_path, retention_hours=1)
    media_id, _ = save_record(store, owner=456)
    sent = SimpleNamespace(chat=SimpleNamespace(id=456), message_id=77)
    bot = SimpleNamespace(send_message=AsyncMock(return_value=sent), edit_message_text=AsyncMock())
    origin = PublicOrigin("https://new-address.app.lhr.life")
    await refresh_players(bot, store, origin)
    bot.send_message.assert_awaited_once()
    call = bot.send_message.await_args
    assert call.kwargs["chat_id"] == 456
    assert call.kwargs["reply_markup"].inline_keyboard[0][0].web_app.url == f"{origin.url}/#media_id={media_id}"
    assert store.get(media_id)["replies"] == [{"chat_id": 456, "message_id": 77}]
    bot.edit_message_text.assert_not_awaited()
    await refresh_players(bot, store, origin)
    assert bot.send_message.await_count == 1
    bot.edit_message_text.assert_awaited_once()


async def test_refresh_continues_after_deleted_or_uneditable_message(tmp_path):
    store = Store(tmp_path, retention_hours=1)
    media_id, _ = save_record(store)
    store.remember_reply(media_id, 123, 10)
    store.remember_reply(media_id, 123, 11)
    error = TelegramBadRequest(method=EditMessageText(chat_id=123, message_id=10, text="test"),
                               message="message to edit not found")
    bot = SimpleNamespace(edit_message_text=AsyncMock(side_effect=[error, None]))
    await refresh_players(bot, store, PublicOrigin("https://new-address.app.lhr.life"))
    assert bot.edit_message_text.await_count == 2
    assert bot.edit_message_text.await_args_list[-1].kwargs["message_id"] == 11
