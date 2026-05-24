"""Spiralead Telegram editor bot.

Batsheva sends a Telegram message describing a change to spiralead.com (or a
photo). Claude edits a working copy of the site; the change is shown as a live
preview link. When she replies "publish", the change is committed and pushed,
and GitHub Pages takes it live.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
import uuid
from collections import deque
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

from fastapi import FastAPI, Request, Response
from fastapi.staticfiles import StaticFiles

import config
import agent
import site_repo
import telegram_client as tg

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
)
logger = logging.getLogger("spiralead-bot")


# ── per-chat draft session ────────────────────────────────────────────────────

@dataclass
class Session:
    messages: list[dict] = field(default_factory=list)
    staging: dict[str, str] = field(default_factory=dict)  # staging_id -> file path
    has_draft: bool = False
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


_sessions: dict[int, Session] = {}
_seen_updates: deque[int] = deque(maxlen=2000)


def _session(chat_id: int) -> Session:
    if chat_id not in _sessions:
        _sessions[chat_id] = Session()
    return _sessions[chat_id]


# ── lifecycle ─────────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    os.makedirs(config.STAGING_DIR, exist_ok=True)
    try:
        await asyncio.to_thread(site_repo.ensure_repo)
        logger.info("Site working copy ready at %s", config.SITE_WORKDIR)
    except Exception:
        logger.exception("Failed to prepare site working copy")
    if config.PUBLIC_BASE_URL and config.TELEGRAM_BOT_TOKEN:
        url = f"{config.PUBLIC_BASE_URL}/webhook/telegram"
        await tg.set_webhook(url, config.TELEGRAM_WEBHOOK_SECRET)
    yield


app = FastAPI(title="Spiralead Telegram Bot", lifespan=lifespan)

# Serve the current draft (the working copy) for preview. The site uses relative
# asset paths, so index.html at /preview/ resolves css/, js/, images/ correctly.
os.makedirs(config.SITE_WORKDIR, exist_ok=True)
app.mount("/preview", StaticFiles(directory=config.SITE_WORKDIR, html=True), name="preview")


@app.get("/health")
async def health():
    return {"status": "ok", "model": config.CLAUDE_MODEL}


# ── Telegram webhook ──────────────────────────────────────────────────────────

@app.post("/webhook/telegram")
async def telegram_webhook(request: Request):
    if config.TELEGRAM_WEBHOOK_SECRET:
        token = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
        if token != config.TELEGRAM_WEBHOOK_SECRET:
            return Response(status_code=403)

    update = await request.json()
    update_id = update.get("update_id")
    if update_id in _seen_updates:
        return {"ok": True}
    if update_id is not None:
        _seen_updates.append(update_id)

    message = update.get("message")
    if not message:
        return {"ok": True}

    chat_id = message["chat"]["id"]
    user_id = message.get("from", {}).get("id")

    if config.ALLOWED_TELEGRAM_USER_IDS and user_id not in config.ALLOWED_TELEGRAM_USER_IDS:
        logger.warning("Rejected message from unauthorized user %s", user_id)
        await tg.send_message(chat_id, "Sorry, this bot is private.")
        return {"ok": True}

    # Process in the background so we acknowledge Telegram immediately (edits can
    # take 30-60s; otherwise Telegram retries and we'd double-process).
    asyncio.create_task(_handle_message(chat_id, message))
    return {"ok": True}


# ── message handling ──────────────────────────────────────────────────────────

HELP = (
    "Hi Batsheva! I'm your website assistant for spiralead.com.\n\n"
    "Just tell me what to change, for example:\n"
    "  - \"Change the headline to ...\"\n"
    "  - \"Update my bio to say ...\"\n"
    "  - \"Make the main color a warmer gold\"\n"
    "  - Send me a photo and say \"use this as my profile picture\"\n\n"
    "After each change I'll send you a PREVIEW link. When you're happy, reply "
    "\"publish\" and it goes live. Reply \"cancel\" to throw the draft away.\n\n"
    "Commands: publish · cancel · preview · help"
)

_PUBLISH = {"publish", "publier", "go live", "send it", "make it live"}
_CANCEL = {"cancel", "annuler", "discard", "start over", "undo", "annule"}
_PREVIEW = {"preview", "apercu", "aperçu", "link", "lien"}
_HELP = {"help", "aide", "/start", "start", "/help"}


def _preview_url() -> str:
    base = config.PUBLIC_BASE_URL or ""
    return f"{base}/preview/?v={int(time.time())}"


async def _handle_message(chat_id: int, message: dict) -> None:
    sess = _session(chat_id)
    async with sess.lock:
        try:
            await _process(chat_id, message, sess)
        except Exception:
            logger.exception("Error processing message")
            await tg.send_message(
                chat_id,
                "Something went wrong on my side. Please try again in a moment.",
            )


async def _process(chat_id: int, message: dict, sess: Session) -> None:
    text = (message.get("text") or message.get("caption") or "").strip()
    photo = message.get("photo")
    document = message.get("document")
    is_image_doc = bool(document and str(document.get("mime_type", "")).startswith("image/"))

    has_image = bool(photo) or is_image_doc

    # Plain-text commands (only when no image is attached).
    if not has_image and text:
        lowered = text.lower()
        if lowered in _HELP:
            await tg.send_message(chat_id, HELP)
            return
        if lowered in _PREVIEW:
            if sess.has_draft:
                await tg.send_message(chat_id, f"Here's your draft preview:\n{_preview_url()}")
            else:
                await tg.send_message(chat_id, "You don't have a draft right now. Tell me a change to make.")
            return
        if lowered in _PUBLISH:
            await _publish(chat_id, sess)
            return
        if lowered in _CANCEL:
            await _cancel(chat_id, sess)
            return

    # Download any attached image into the staging area.
    upload_note = ""
    if has_image:
        try:
            if photo:
                file_id = photo[-1]["file_id"]  # largest size
                ext = "jpg"
            else:
                file_id = document["file_id"]
                fname = document.get("file_name", "")
                ext = (fname.rsplit(".", 1)[-1] if "." in fname else "jpg").lower()
            staging_id = f"{uuid.uuid4().hex[:8]}.{ext}"
            dest = os.path.join(config.STAGING_DIR, staging_id)
            await tg.download_file(file_id, dest)
            sess.staging[staging_id] = dest
            upload_note = (
                f"\n\n[The user uploaded an image. staging_id = \"{staging_id}\". "
                f"Use the save_image tool to place it under images/ if relevant.]"
            )
        except Exception:
            logger.exception("Failed to download uploaded image")
            await tg.send_message(chat_id, "I couldn't download that image — please try sending it again.")
            return

    if not text and not upload_note:
        await tg.send_message(chat_id, HELP)
        return

    user_text = text or "Please use the image I just sent."
    sess.messages.append({"role": "user", "content": user_text + upload_note})

    await tg.send_typing(chat_id)
    await tg.send_message(chat_id, "On it — making your change now. ✍️")

    async def status() -> None:
        await tg.send_typing(chat_id)

    summary = await agent.run_agent(sess.messages, sess.staging, on_status=status)

    if site_repo.has_changes():
        sess.has_draft = True
        await tg.send_message(
            chat_id,
            f"{summary}\n\nPreview your site here:\n{_preview_url()}\n\n"
            "Reply \"publish\" to make it live, keep describing more changes, "
            "or \"cancel\" to discard.",
        )
    else:
        # No file changes — likely a clarifying question or nothing to do.
        await tg.send_message(chat_id, summary)


async def _publish(chat_id: int, sess: Session) -> None:
    if not site_repo.has_changes():
        await tg.send_message(chat_id, "There's no draft to publish right now.")
        return
    await tg.send_message(chat_id, "Publishing your changes... 🚀")
    try:
        await asyncio.to_thread(site_repo.publish, "Update website via Telegram assistant")
    except Exception:
        logger.exception("Publish failed")
        await tg.send_message(chat_id, "I couldn't publish just now — please try again in a minute.")
        return
    _reset(sess)
    await tg.send_message(
        chat_id,
        f"Done! Your changes are live. They'll appear on {config.LIVE_SITE_URL} "
        "within about a minute (refresh the page if you don't see them yet).",
    )


async def _cancel(chat_id: int, sess: Session) -> None:
    try:
        await asyncio.to_thread(site_repo.discard)
    except Exception:
        logger.exception("Discard failed")
    _reset(sess)
    await tg.send_message(chat_id, "Draft discarded. Your live site is unchanged.")


def _reset(sess: Session) -> None:
    sess.messages.clear()
    for path in sess.staging.values():
        try:
            os.remove(path)
        except OSError:
            pass
    sess.staging.clear()
    sess.has_draft = False
