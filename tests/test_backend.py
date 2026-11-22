import hashlib
import hmac
import json
import time
from types import SimpleNamespace
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import pytest
import pytest_asyncio
from aiohttp.test_utils import TestClient, TestServer

from circlebot.auth import AuthError, validate_init_data
from circlebot.speech import make_cues
from circlebot.store import Store
from circlebot.web import create_app


TOKEN = "123456789:TEST_ONLY_NOT_A_REAL_BOT_TOKEN"
OWNER = 12345


def signed_init(user_id=OWNER, *, auth_date=None, **fields):
    """Construct Telegram's wire format independently of application helpers."""
    values = {
        "auth_date": str(int(time.time()) if auth_date is None else auth_date),
        "query_id": "test-session",
        "user": json.dumps({"id": user_id, "first_name": "Тест"}, ensure_ascii=False),
        **fields,
    }
    check = "\n".join(f"{key}={value}" for key, value in sorted(values.items()))
    secret = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
    values["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(values)


def test_init_data_accepts_authenticated_user():
    assert validate_init_data(signed_init(auth_date=1000), TOKEN, now=1001) == OWNER


def test_init_data_rejects_tampering():
    values = dict(parse_qsl(signed_init(auth_date=1000)))
    values["user"] = json.dumps({"id": OWNER + 1})
    with pytest.raises(AuthError):
        validate_init_data(urlencode(values), TOKEN, now=1001)


@pytest.mark.parametrize("timestamp", [0, 1031])
def test_init_data_rejects_expired_and_future_timestamps(timestamp):
    with pytest.raises(AuthError):
        validate_init_data(signed_init(auth_date=timestamp), TOKEN, now=1000, max_age=100)


@pytest.mark.parametrize("duplicate", ["user", "auth_date", "hash"])
def test_init_data_rejects_duplicate_fields(duplicate):
    raw = signed_init(auth_date=1000)
    value = dict(parse_qsl(raw))[duplicate]
    with pytest.raises(AuthError):
        validate_init_data(raw + "&" + urlencode({duplicate: value}), TOKEN, now=1001)


@pytest.mark.parametrize("user_id", [True, "12345", -1, 0])
def test_init_data_rejects_invalid_user_ids(user_id):
    with pytest.raises(AuthError):
        validate_init_data(signed_init(user_id, auth_date=1000), TOKEN, now=1001)


@pytest_asyncio.fixture
async def backend(tmp_path):
    config = SimpleNamespace(token=TOKEN, allowed_users=frozenset())
    store = Store(tmp_path / "media", retention_hours=1)
    media_id, folder = store.create()
    (folder / "video.mp4").write_bytes(b"0123456789abcdef")
    store.save(media_id, owner=OWNER, segments=[{"start": 0, "end": 1, "text": "Привет!"}], language="ru")
    async with TestClient(TestServer(create_app(config, store))) as client:
        yield SimpleNamespace(client=client, store=store, media_id=media_id, folder=folder, config=config)


async def open_session(backend, user_id=OWNER, **overrides):
    return await backend.client.post("/api/session", json={
        "init_data": signed_init(user_id), "media_id": backend.media_id, **overrides,
    })


async def media_url(backend):
    response = await open_session(backend)
    assert response.status == 200
    return (await response.json())["media_url"]


def change_query(url, **changes):
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query))
    query.update(changes)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


async def test_session_returns_owner_cues_and_signed_local_media(backend):
    response = await open_session(backend)
    assert response.status == 200
    payload = await response.json()
    assert payload["segments"] == [{"start": 0, "end": 1, "text": "Привет!"}]
    assert payload["language"] == "ru"
    assert payload["media_url"].startswith(f"/media/{backend.media_id}?")
    assert TOKEN not in json.dumps(payload)
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["Referrer-Policy"] == "no-referrer"


async def test_other_user_cannot_open_owner_session(backend):
    response = await open_session(backend, OWNER + 1)
    assert response.status == 404
    assert "media_url" not in await response.json()


@pytest.mark.parametrize("payload", [{}, {"media_id": "anything"}, {"init_data": ""}, {"init_data": 123}, []])
async def test_session_rejects_missing_or_invalid_authorization(backend, payload):
    response = await backend.client.post("/api/session", json=payload)
    assert response.status == 401


async def test_session_rejects_missing_media_id_and_invalid_json(backend):
    response = await backend.client.post("/api/session", json={"init_data": signed_init()})
    assert response.status == 401
    malformed = await backend.client.post("/api/session", data="{", headers={"Content-Type": "application/json"})
    assert malformed.status == 401


async def test_session_respects_user_allowlist(backend):
    backend.config.allowed_users = frozenset({OWNER + 1})
    response = await open_session(backend)
    assert response.status == 401


async def test_media_supports_authenticated_byte_ranges(backend):
    url = await media_url(backend)
    response = await backend.client.get(url, headers={"Range": "bytes=2-5"})
    assert response.status == 206
    assert await response.read() == b"2345"
    assert response.headers["Content-Range"] == "bytes 2-5/16"
    assert response.headers["Content-Type"] == "video/mp4"
    assert response.headers["Cache-Control"] == "no-store"
    complete = await backend.client.get(url)
    assert complete.status == 200
    assert await complete.read() == b"0123456789abcdef"


async def test_media_rejects_missing_tampered_and_expired_signatures(backend):
    url = await media_url(backend)
    for candidate in [f"/media/{backend.media_id}", change_query(url, signature="a" * 64),
                      change_query(url, expires="0"), change_query(url, expires="not-a-number")]:
        response = await backend.client.get(candidate)
        assert response.status == 404


async def test_media_signature_cannot_be_reused_for_another_record(backend):
    url = await media_url(backend)
    other_id, folder = backend.store.create()
    (folder / "video.mp4").write_bytes(b"other-user-content")
    backend.store.save(other_id, owner=OWNER + 1, segments=[], language="ru")
    response = await backend.client.get(url.replace(backend.media_id, other_id))
    assert response.status == 404


async def test_retention_revokes_session_and_existing_media_link(backend):
    url = await media_url(backend)
    metadata_path = backend.folder / "metadata.json"
    metadata = json.loads(metadata_path.read_text())
    metadata["created"] = time.time() - 3601
    metadata_path.write_text(json.dumps(metadata))
    assert backend.store.get(backend.media_id) is None
    assert (await open_session(backend)).status == 404
    assert (await backend.client.get(url)).status == 404
    backend.store.cleanup()
    assert not backend.folder.exists()


async def test_deletion_revokes_previously_issued_link(backend):
    url = await media_url(backend)
    backend.store.delete(backend.media_id)
    assert not backend.folder.exists()
    assert (await open_session(backend)).status == 404
    assert (await backend.client.get(url)).status == 404


async def test_missing_video_is_not_exposed(backend):
    url = await media_url(backend)
    (backend.folder / "video.mp4").unlink()
    assert (await open_session(backend)).status == 404
    assert (await backend.client.get(url)).status == 404


@pytest.mark.parametrize("media_id", ["../outside", "/etc/passwd", "..\\outside", "%2e%2e%2foutside", "not-a-uuid"])
def test_store_rejects_path_traversal(tmp_path, media_id):
    store = Store(tmp_path / "media", retention_hours=1)
    outside = tmp_path / "outside"
    outside.write_text("must remain")
    assert store.get(media_id) is None
    with pytest.raises(ValueError):
        store.directory(media_id)
    with pytest.raises(ValueError):
        store.delete(media_id)
    assert outside.read_text() == "must remain"


async def test_session_rejects_path_traversal(backend):
    response = await open_session(backend, media_id="../../etc/passwd")
    assert response.status == 404


def word(text, start, end):
    return SimpleNamespace(word=text, start=start, end=end)


def segment(text="", start=0, end=10, words=None):
    return SimpleNamespace(text=text, start=start, end=end, words=words)


def test_cues_stay_short_preserve_words_and_do_not_overlap():
    words = [word(" " + value, i * .6, i * .6 + .5) for i, value in enumerate(
        "Это длинная запись которую нужно разделить на короткие удобные субтитры без потери слов".split())]
    cues = make_cues([segment(words=words)])
    assert len(cues) > 2
    assert " ".join(cue["text"] for cue in cues) == " ".join(w.word.strip() for w in words)
    for cue in cues:
        assert 0 <= cue["start"] < cue["end"]
        assert len(cue["text"]) <= 44
        assert cue["end"] - cue["start"] <= 3
    assert all(left["end"] <= right["start"] for left, right in zip(cues, cues[1:]))


def test_cues_split_at_sentences_and_trim_overlapping_timestamps():
    cues = make_cues([
        segment(words=[word(" Привет!", 0, 1), word(" Следующая", .9, 1.5), word(" фраза.", 1.5, 2)]),
        segment(words=[word(" Конец.", 1.9, 3)]),
    ])
    assert [cue["text"] for cue in cues] == ["Привет!", "Следующая фраза.", "Конец."]
    assert [(cue["start"], cue["end"]) for cue in cues] == [(0, 1), (1, 2), (2, 3)]


def test_cues_skip_silence_and_invalid_intervals():
    assert make_cues([segment(text="   "), segment(text="bad", start=2, end=1)]) == []


def test_cues_without_word_timestamps_still_use_short_phrases():
    text = "Это запись без таймкодов отдельных слов которую всё равно нужно показать короткими субтитрами"
    cues = make_cues([segment(text=text, start=2, end=14, words=None)])
    assert len(cues) > 1
    assert " ".join(cue["text"] for cue in cues) == text
    assert cues[0]["start"] == pytest.approx(2)
    assert cues[-1]["end"] == pytest.approx(14)
    for cue in cues:
        assert len(cue["text"]) <= 44
        assert 0 < cue["end"] - cue["start"] <= 3 + 1e-9
    assert all(left["end"] <= right["start"] for left, right in zip(cues, cues[1:]))
