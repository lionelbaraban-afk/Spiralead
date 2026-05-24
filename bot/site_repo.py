"""Manages a local working copy of the Spiralead website repository.

The bot keeps a clone of the site in SITE_WORKDIR. Uncommitted changes in that
working tree ARE the current draft — they're served as a live preview and only
become public when published (committed to the live branch and pushed, which
triggers a GitHub Pages rebuild).

All file operations are sandboxed: writes are restricted to the site's editable
areas (root *.html, css/, js/, images/) and nothing can escape the repo or touch
.git / the bot/ folder.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess

import config

logger = logging.getLogger(__name__)

_WORK = os.path.abspath(config.SITE_WORKDIR)


# ── git plumbing ──────────────────────────────────────────────────────────────

def _remote_url() -> str:
    return f"https://x-access-token:{config.GITHUB_TOKEN}@github.com/{config.GITHUB_REPO}.git"


def _git(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": config.GIT_AUTHOR_NAME,
        "GIT_AUTHOR_EMAIL": config.GIT_AUTHOR_EMAIL,
        "GIT_COMMITTER_NAME": config.GIT_AUTHOR_NAME,
        "GIT_COMMITTER_EMAIL": config.GIT_AUTHOR_EMAIL,
        "GIT_TERMINAL_PROMPT": "0",
    }
    result = subprocess.run(
        ["git", "-C", _WORK, *args],
        capture_output=True,
        text=True,
        env=env,
    )
    if check and result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result


def ensure_repo() -> None:
    """Clone the repo if missing, otherwise hard-reset the working copy to a clean
    state matching the remote branch. Called at startup and after publish/discard."""
    if not os.path.isdir(os.path.join(_WORK, ".git")):
        parent = os.path.dirname(_WORK) or "."
        os.makedirs(parent, exist_ok=True)
        if os.path.isdir(_WORK):
            shutil.rmtree(_WORK)
        logger.info("Cloning %s (branch %s)", config.GITHUB_REPO, config.SITE_BRANCH)
        res = subprocess.run(
            ["git", "clone", "--branch", config.SITE_BRANCH, "--single-branch",
             _remote_url(), _WORK],
            capture_output=True, text=True,
        )
        if res.returncode != 0:
            raise RuntimeError(f"git clone failed: {res.stderr.strip()}")
    else:
        _git("remote", "set-url", "origin", _remote_url())
        _git("fetch", "origin", config.SITE_BRANCH)
        _git("checkout", config.SITE_BRANCH)
        _git("reset", "--hard", f"origin/{config.SITE_BRANCH}")
        _git("clean", "-fd")


def has_changes() -> bool:
    return bool(_git("status", "--porcelain").stdout.strip())


def change_summary() -> str:
    return _git("status", "--short").stdout.strip()


def publish(commit_message: str) -> None:
    """Commit the current draft and push it live."""
    _git("add", "-A")
    _git("commit", "-m", commit_message)
    _push_with_retry()


def discard() -> None:
    """Throw away the current draft, restoring the working copy to the live state."""
    _git("reset", "--hard", f"origin/{config.SITE_BRANCH}")
    _git("clean", "-fd")


def _push_with_retry() -> None:
    import time
    delay = 2
    last = None
    for attempt in range(4):
        res = _git("push", "origin", config.SITE_BRANCH, check=False)
        if res.returncode == 0:
            return
        last = res.stderr.strip()
        logger.warning("git push attempt %d failed: %s", attempt + 1, last)
        time.sleep(delay)
        delay *= 2
    raise RuntimeError(f"git push failed after retries: {last}")


# ── path sandboxing ───────────────────────────────────────────────────────────

def _norm(rel: str) -> str:
    return rel.strip().lstrip("/").replace("\\", "/")


def _abs(rel: str) -> str:
    rel = _norm(rel)
    parts = rel.split("/")
    if not rel or ".." in parts or parts[0] in (".git", "bot"):
        raise ValueError(f"Path not allowed: {rel}")
    path = os.path.abspath(os.path.join(_WORK, rel))
    if path != _WORK and not path.startswith(_WORK + os.sep):
        raise ValueError(f"Path escapes repository: {rel}")
    return path


def is_editable(rel: str) -> bool:
    """Writable areas: root-level *.html, and anything under css/ js/ images/."""
    rel = _norm(rel)
    parts = rel.split("/")
    if ".." in parts or parts[0] in (".git", "bot"):
        return False
    if parts[0] in ("css", "js", "images"):
        return True
    if len(parts) == 1 and rel.endswith(".html"):
        return True
    return False


# ── file operations (used by Claude's tools) ──────────────────────────────────

_TEXT_EXTS = (".html", ".css", ".js", ".txt", ".md", ".json", ".xml", ".svg")


def list_files() -> list[str]:
    out: list[str] = []
    for root, dirs, files in os.walk(_WORK):
        dirs[:] = [d for d in dirs if d not in (".git", "bot")]
        for name in files:
            full = os.path.join(root, name)
            rel = os.path.relpath(full, _WORK).replace("\\", "/")
            if rel.split("/")[0] in (".git", "bot"):
                continue
            out.append(rel)
    return sorted(out)


def read_text(rel: str) -> str:
    path = _abs(rel)
    if not os.path.isfile(path):
        raise FileNotFoundError(f"No such file: {_norm(rel)}")
    if not _norm(rel).endswith(_TEXT_EXTS):
        raise ValueError(f"Not a text file: {_norm(rel)}")
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def write_text(rel: str, content: str) -> None:
    if not is_editable(rel):
        raise ValueError(f"Not allowed to write here: {_norm(rel)}")
    path = _abs(rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)


def edit_text(rel: str, old: str, new: str) -> int:
    """Replace all occurrences of `old` with `new`. Returns the count replaced."""
    content = read_text(rel)
    count = content.count(old)
    if count == 0:
        raise ValueError(f"Text to replace was not found in {_norm(rel)}")
    write_text(rel, content.replace(old, new))
    return count


def rename(src: str, dst: str) -> None:
    if not is_editable(dst):
        raise ValueError(f"Not allowed to move into: {_norm(dst)}")
    src_path = _abs(src)
    dst_path = _abs(dst)
    if not os.path.exists(src_path):
        raise FileNotFoundError(f"No such file: {_norm(src)}")
    os.makedirs(os.path.dirname(dst_path), exist_ok=True)
    shutil.move(src_path, dst_path)


def place_image(staging_path: str, dst: str) -> None:
    """Copy an uploaded image from the staging area into the site."""
    if not is_editable(dst):
        raise ValueError(f"Images must go under images/ : {_norm(dst)}")
    if _norm(dst).split("/")[0] != "images":
        raise ValueError("Images must be placed under images/")
    if not os.path.isfile(staging_path):
        raise FileNotFoundError("Uploaded image is no longer available")
    dst_path = _abs(dst)
    os.makedirs(os.path.dirname(dst_path), exist_ok=True)
    shutil.copyfile(staging_path, dst_path)
