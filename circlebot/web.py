import asyncio
import logging
import secrets
import time
from pathlib import Path

from aiohttp import web

from .auth import AuthError, media_signature, validate_init_data, validate_media_signature


def create_app(config, store):
    secret = secrets.token_bytes(32)
    web_root = Path(__file__).resolve().parent.parent / "web"

    @web.middleware
    async def security(request, handler):
        try:
            response = await handler(request)
        except web.HTTPException as exc:
            response = exc
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self' https://telegram.org; "
            "style-src 'self'; connect-src 'self'; media-src 'self'; img-src 'self' data:; "
            "base-uri 'none'; object-src 'none'"
        )
        if isinstance(response, web.HTTPException):
            raise response
        return response

    app = web.Application(middlewares=[security], client_max_size=20000)

    async def index(request):
        return web.FileResponse(web_root / "index.html")

    async def health(request):
        return web.json_response({"ok": True})

    async def session(request):
        try:
            data = await request.json()
            if not isinstance(data, dict) or not isinstance(data.get("init_data"), str):
                raise AuthError("Откройте плеер из Telegram")
            user_id = validate_init_data(data["init_data"], config.token)
            if config.allowed_users and user_id not in config.allowed_users:
                raise AuthError("Доступ ограничен владельцем")
            media_id = data.get("media_id")
            if not isinstance(media_id, str):
                raise ValueError
            metadata = store.get(media_id)
            if metadata is None or metadata["owner"] != user_id:
                return web.json_response({"error": "Запись недоступна или срок хранения истёк"}, status=404)
            expires = int(time.time()) + 3600
            signature = media_signature(secret, media_id, expires)
            logging.getLogger(__name__).info("Player session authorized")
            return web.json_response({
                "media_url": f"/media/{media_id}?expires={expires}&signature={signature}",
                "segments": metadata["segments"], "language": metadata["language"],
            })
        except (AuthError, ValueError, TypeError):
            return web.json_response({"error": "Сессия недействительна. Откройте плеер кнопкой бота"}, status=401)

    async def media(request):
        media_id = request.match_info["media_id"]
        try:
            expires = int(request.query.get("expires", "0"))
            if not validate_media_signature(secret, media_id, expires, request.query.get("signature", "")):
                raise ValueError
            if store.get(media_id) is None:
                raise ValueError
            return web.FileResponse(store.directory(media_id) / "video.mp4", headers={"Content-Type": "video/mp4"})
        except (ValueError, TypeError):
            raise web.HTTPNotFound()

    async def cleanup_loop(app):
        async def loop():
            while True:
                await asyncio.to_thread(store.cleanup)
                await asyncio.sleep(300)
        task = asyncio.create_task(loop())
        yield
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    app.cleanup_ctx.append(cleanup_loop)
    app.router.add_get("/", index)
    app.router.add_get("/health", health)
    app.router.add_post("/api/session", session)
    app.router.add_get("/media/{media_id}", media)
    app.router.add_static("/static/", web_root, show_index=False)
    return app
