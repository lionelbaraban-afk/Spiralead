"""Thin async wrapper around the Telegram Bot API.

Only the few methods this bot needs: sending messages, the typing indicator,
downloading photos/documents, and registering the webhook.
"""

from __future__ import annotations

import logging

import httpx

import config

logger = logging.getLogger(__name__)

_API = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}"
_FILE_API = f"https://api.telegram.org/file/bot{config.TELEGRAM_BOT_TOKEN}"


async def send_message(chat_id: int, text: str) -> None:
    """Send a plain-text message, splitting if it exceeds Telegram's 4096 limit."""
    async with httpx.AsyncClient(timeout=30) as client:
        for chunk in _split(text, 4000):
            try:
                await client.post(
                    f"{_API}/sendMessage",
                    json={
                        "chat_id": chat_id,
                        "text": chunk,
                        "disable_web_page_preview": True,
                    },
                )
            except Exception:
                logger.exception("Failed to send Telegram message")


async def send_typing(chat_id: int) -> None:
    async with httpx.AsyncClient(timeout=15) as client:
        try:
            await client.post(
                f"{_API}/sendChatAction",
                json={"chat_id": chat_id, "action": "typing"},
            )
        except Exception:
            logger.debug("sendChatAction failed", exc_info=True)


async def download_file(file_id: str, dest_path: str) -> None:
    """Resolve a Telegram file_id and download its bytes to dest_path."""
    async with httpx.AsyncClient(timeout=120) as client:
        resp = await client.get(f"{_API}/getFile", params={"file_id": file_id})
        resp.raise_for_status()
        file_path = resp.json()["result"]["file_path"]
        data = await client.get(f"{_FILE_API}/{file_path}")
        data.raise_for_status()
        with open(dest_path, "wb") as f:
            f.write(data.content)


async def set_webhook(url: str, secret: str) -> bool:
    async with httpx.AsyncClient(timeout=30) as client:
        try:
            resp = await client.post(
                f"{_API}/setWebhook",
                json={
                    "url": url,
                    "secret_token": secret,
                    "allowed_updates": ["message"],
                    "drop_pending_updates": True,
                },
            )
            ok = resp.json().get("ok", False)
            logger.info("setWebhook(%s) -> %s", url, resp.json())
            return ok
        except Exception:
            logger.exception("setWebhook failed")
            return False


def _split(text: str, size: int) -> list[str]:
    if len(text) <= size:
        return [text]
    return [text[i : i + size] for i in range(0, len(text), size)]
