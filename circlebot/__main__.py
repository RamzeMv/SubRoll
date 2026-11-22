import asyncio
import logging

from aiohttp import web
from aiogram import Bot

from .bot import create_dispatcher
from .config import Config
from .speech import Transcriber
from .store import Store
from .web import create_app
from .tunnel import PublicOrigin, run_dev_tunnel


async def main():
    config = Config.load()
    store = Store(config.data_dir, config.retention_hours)
    transcriber = Transcriber(config.model, config.threads, config.language)
    bot = Bot(config.token)
    runner = web.AppRunner(create_app(config, store), access_log=None)
    origin = PublicOrigin("" if config.dev_tunnel else config.public_url)
    tunnel_task = None
    try:
        me = await bot.get_me()
        webhook = await bot.get_webhook_info()
        if webhook.url:
            raise RuntimeError("Обнаружен действующий webhook. Удалите его явно перед запуском polling.")
        await runner.setup()
        await web.TCPSite(runner, config.host, config.port).start()
        logging.info("Bot @%s ready on %s:%d", me.username, config.host, config.port)
        if config.dev_tunnel and config.output_mode == "mini_app":
            if config.port != 8080:
                raise ValueError("DEV_TUNNEL requires PORT=8080")
            tunnel_task = asyncio.create_task(run_dev_tunnel(bot, store, origin))
        dispatcher = create_dispatcher(config, store, transcriber, origin)
        await dispatcher.start_polling(bot, allowed_updates=dispatcher.resolve_used_update_types(), tasks_concurrency_limit=8)
    finally:
        if tunnel_task:
            tunnel_task.cancel()
            await asyncio.gather(tunnel_task, return_exceptions=True)
        await runner.cleanup()
        await bot.session.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    for name in ("httpx", "httpcore", "aiohttp.access"):
        logging.getLogger(name).setLevel(logging.WARNING)
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        logging.error("Startup stopped (%s). Check configuration and network.", type(exc).__name__)
        raise SystemExit(1) from None
