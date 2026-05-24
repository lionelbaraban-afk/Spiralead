# Spiralead Telegram Editor Bot

A Telegram bot that lets Batsheva update **spiralead.com** by chatting in plain
language. She describes a change (or sends a photo); Claude edits the website's
files; the bot sends back a **preview link**; when she replies **"publish"**, the
change is committed and pushed to GitHub, and GitHub Pages takes it live.

```
Batsheva (Telegram)
      │  "change my headline to ..."  /  a photo
      ▼
Telegram webhook ──► Claude (tool-use) edits a working copy of the site
      │
      ├─ preview served at  /preview  (the draft, before it's public)
      │
      └─ "publish" ──► git commit + push to main ──► GitHub Pages ──► spiralead.com
```

## How it works

- The bot keeps a clone of the Spiralead repo. **Uncommitted changes in that copy
  are the current draft.** They are shown via the `/preview` link but are not
  public until published.
- "publish" commits the draft to the live branch and pushes it. GitHub Pages
  rebuilds (usually within a minute).
- "cancel" throws the draft away and restores the live state.
- Only Telegram user IDs in `ALLOWED_TELEGRAM_USER_IDS` can use the bot.

## One-time setup

### 1. Create the Telegram bot
1. In Telegram, message **@BotFather**, send `/newbot`, follow the prompts.
2. Copy the **bot token** it gives you → `TELEGRAM_BOT_TOKEN`.
3. Message **@userinfobot** to get Batsheva's (and your) numeric user IDs →
   `ALLOWED_TELEGRAM_USER_IDS` (comma-separated).

### 2. Create a GitHub token
Create a **fine-grained Personal Access Token** scoped to the `Spiralead` repo
only, with **Contents: Read and write** → `GITHUB_TOKEN`.

### 3. Get an Anthropic API key
From the Anthropic Console → `ANTHROPIC_API_KEY`.

### 4. Deploy on Railway
1. New project → Deploy from this GitHub repo.
2. Set the service **Root Directory** to `bot`.
3. Add all the environment variables from `.env.example` (Railway dashboard →
   Variables). Generate `TELEGRAM_WEBHOOK_SECRET` with e.g. `openssl rand -hex 16`.
4. Deploy. Once Railway assigns a public URL, set `PUBLIC_BASE_URL` to it
   (e.g. `https://spiralead-bot.up.railway.app`) and redeploy.

On startup the bot automatically registers its Telegram webhook (using
`PUBLIC_BASE_URL`), so there's nothing else to wire up. Visit `/health` to
confirm it's running.

### 5. Confirm GitHub Pages
The site must be served from the `SITE_BRANCH` (default `main`). The repo's
`_config.yml` keeps this `bot/` folder out of the published site.

## Using it

Batsheva just messages the bot:
- "Change the headline to **Lead with Clarity**"
- "Update my bio to say ..."
- "Make the gold a bit warmer"
- Sends a photo + "use this as my About photo"

Then: **preview** → **publish** (or **cancel**). `help` shows the menu.

## Environment variables
See `.env.example`. Notable optional ones:
- `CLAUDE_MODEL` — defaults to `claude-opus-4-7`; set `claude-sonnet-4-6` for
  lower cost / faster replies.
- `CLAUDE_THINKING` — `adaptive` (default) or `off`.

## Local development
```bash
cd bot
cp .env.example .env   # fill in values
pip install -r requirements.txt
uvicorn app:app --reload --port 8000
```
Expose it (e.g. with a tunnel) and set `PUBLIC_BASE_URL` to the public URL so the
webhook and preview links work.
