import hashlib
import hmac
import json
import time
from urllib.parse import parse_qsl


class AuthError(ValueError):
    pass


def validate_init_data(raw: str, token: str, *, now: float | None = None, max_age: int = 3600) -> int:
    if not raw or len(raw) > 16384:
        raise AuthError("Откройте плеер кнопкой внутри Telegram")
    pairs = parse_qsl(raw, keep_blank_values=True, strict_parsing=True)
    values = dict(pairs)
    if len(values) != len(pairs):
        raise AuthError("Повторяющиеся поля авторизации")
    supplied = values.pop("hash", "")
    check = "\n".join(f"{key}={value}" for key, value in sorted(values.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    expected = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(supplied, expected):
        raise AuthError("Ошибка подписи Telegram")
    try:
        timestamp = int(values["auth_date"])
        current = time.time() if now is None else now
        if not -30 <= current - timestamp <= max_age:
            raise AuthError("Сессия устарела. Откройте плеер заново")
        user = json.loads(values["user"])
        if type(user["id"]) is not int or user["id"] <= 0:
            raise ValueError
        return user["id"]
    except (KeyError, TypeError, ValueError) as exc:
        if isinstance(exc, AuthError):
            raise
        raise AuthError("Некорректная авторизация") from None


def media_signature(secret: bytes, media_id: str, expires: int) -> str:
    return hmac.new(secret, f"{media_id}:{expires}".encode(), hashlib.sha256).hexdigest()


def validate_media_signature(secret: bytes, media_id: str, expires: int, signature: str) -> bool:
    return time.time() < expires <= time.time() + 3630 and hmac.compare_digest(
        media_signature(secret, media_id, expires), signature
    )
