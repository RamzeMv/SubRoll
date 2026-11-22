"""Explicitly enabled localhost.run development tunnel; never used in production."""
import asyncio
import logging
import re
from dataclasses import dataclass

from aiohttp import ClientSession, ClientTimeout
from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter

from .bot import make_player_button

log = logging.getLogger(__name__)


@dataclass
class PublicOrigin:
    url: str


def tunnel_origin(line: str) -> str | None:
    if "tunneled with tls termination" not in line:
        return None
    found = re.search(r"https://([a-z0-9-]+\.app\.lhr\.life)(?=\s|$)", line.strip())
    return f"https://{found.group(1)}" if found else None


async def telegram_retry(operation, **kwargs):
    for attempt in range(3):
        try:
            return await operation(**kwargs)
        except TelegramRetryAfter as exc:
            if attempt == 2:
                raise
            await asyncio.sleep(exc.retry_after + 0.2)


async def refresh_players(bot, store, origin):
    for folder in list(store.root.iterdir()):
        if not folder.is_dir():
            continue
        metadata = store.get(folder.name)
        if not metadata:
            continue
        if not metadata.get("replies"):
            try:
                reply = await telegram_retry(
                    bot.send_message, chat_id=metadata["owner"], text="Ссылка плеера обновлена. Ваш кружочек с субтитрами:",
                    reply_markup=make_player_button(origin.url, folder.name),
                )
                store.remember_reply(folder.name, reply.chat.id, reply.message_id)
            except TelegramAPIError:
                log.warning("Could not recover a player button")
            continue
        for reply in metadata.get("replies", []):
            try:
                await telegram_retry(
                    bot.edit_message_text,
                    chat_id=reply["chat_id"], message_id=reply["message_id"],
                    text="Готово. Откройте плеер и нажмите на кружочек.\n"
                         "Субтитры видны только во время воспроизведения.",
                    reply_markup=make_player_button(origin.url, folder.name),
                )
            except TelegramAPIError:
                log.warning("Could not refresh a saved player button")


async def run_dev_tunnel(bot, store, origin):
    from pathlib import Path
    Path(".tools").mkdir(exist_ok=True)
    command = [
        "ssh", "-o", "StrictHostKeyChecking=accept-new", "-o", "UserKnownHostsFile=.tools/known_hosts",
        "-o", "ServerAliveInterval=20", "-o", "ServerAliveCountMax=3", "-o", "ConnectTimeout=15",
        "-o", "ExitOnForwardFailure=yes", "-o", "BatchMode=yes", "-T",
        "-R", "80:127.0.0.1:8080", "nokey@localhost.run",
    ]
    async with ClientSession(timeout=ClientTimeout(total=8)) as client:
        while True:
            process = None
            try:
                process = await asyncio.create_subprocess_exec(
                    *command, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                )
                while line := await process.stdout.readline():
                    url = tunnel_origin(line.decode(errors="replace"))
                    if not url or url == origin.url:
                        continue
                    ready = False
                    for _ in range(5):
                        try:
                            async with client.get(url + "/health", allow_redirects=False) as result:
                                ready = result.status == 200 and await result.json() == {"ok": True}
                        except Exception:
                            ready = False
                        if ready:
                            break
                        await asyncio.sleep(2)
                    if ready:
                        origin.url = url
                        log.info("Development player URL: %s", url)
                        await refresh_players(bot, store, origin)
                    else:
                        raise ConnectionError("Public tunnel health check failed")
                await process.wait()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("Development tunnel reconnecting (%s)", type(exc).__name__)
            finally:
                origin.url = ""
                if process and process.returncode is None:
                    process.terminate()
                    try:
                        await asyncio.wait_for(process.wait(), 5)
                    except TimeoutError:
                        process.kill()
                        await process.wait()
            await asyncio.sleep(5)
