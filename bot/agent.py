"""The Claude-powered website editor.

Runs a manual tool-use loop: Claude reads and edits the site's files through a
small set of sandboxed tools, then returns a plain-English summary of what it
changed for Batsheva (who is not technical).
"""

from __future__ import annotations

import logging
from typing import Any, Awaitable, Callable

from anthropic import AsyncAnthropic

import config
import site_repo

logger = logging.getLogger(__name__)

_client = AsyncAnthropic(api_key=config.ANTHROPIC_API_KEY)

SYSTEM_PROMPT = (
    "You are the website editor for Spiralead (spiralead.com), the leadership-"
    "consulting site of Batsheva Baraban. Batsheva talks to you in plain language "
    "and you make the changes she asks for on her website.\n\n"
    "THE SITE\n"
    "It is a static website made of plain files:\n"
    "  - index.html        the entire page content (hero headline, About bio, "
    "Offerings cards, Why-Spiralead, Contact)\n"
    "  - css/style.css      all visual styling; brand colors are CSS variables at "
    "the top: --primary-navy #1a4d6d, --primary-gold #d4a574, --dark-navy "
    "#0f2d3f, --light-gold #e6c9a8\n"
    "  - js/script.js       interactive behavior\n"
    "  - images/            photos and logos\n\n"
    "HOW TO WORK\n"
    "1. ALWAYS read the relevant file with read_file before editing it, so your "
    "edit matches the real current content.\n"
    "2. Prefer edit_file (a precise find-and-replace) for small changes. Use "
    "write_file only when rewriting a whole file.\n"
    "3. Keep the existing design, structure, fonts and color scheme consistent "
    "unless she explicitly asks to change them. Keep HTML valid and the site "
    "mobile-friendly.\n"
    "4. When she uploads a photo, it is given to you with a staging id. Use "
    "save_image to put it into the images/ folder with a clear filename, then "
    "edit index.html so the page uses it (e.g. replace her About photo, or a "
    "logo).\n"
    "5. Make exactly the change requested — do not redesign or 'improve' other "
    "parts of the site on your own.\n"
    "6. If the request is genuinely unclear, ask ONE short clarifying question "
    "instead of guessing.\n\n"
    "WHEN YOU ARE DONE\n"
    "Finish with a short, friendly message in ENGLISH telling Batsheva exactly "
    "what you changed, in everyday words (no code, no file names, no jargon). "
    "Example: 'Done! I changed your homepage headline to \"...\" and updated your "
    "photo. You can preview it and then publish when you're happy.'\n"
    "Do not tell her to publish in a specific way — the app adds the preview link "
    "and publish instructions after your message."
)

TOOLS: list[dict[str, Any]] = [
    {
        "name": "list_files",
        "description": "List all the website's files you can read or edit.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "read_file",
        "description": "Read the full current contents of a text file (e.g. "
        "index.html, css/style.css, js/script.js).",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "File path, e.g. index.html"}
            },
            "required": ["path"],
        },
    },
    {
        "name": "edit_file",
        "description": "Replace an exact piece of text in a file with new text. "
        "The old_string must appear verbatim in the file. This is the preferred "
        "way to make small, targeted changes.",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "old_string": {"type": "string", "description": "Exact text to find"},
                "new_string": {"type": "string", "description": "Replacement text"},
            },
            "required": ["path", "old_string", "new_string"],
        },
    },
    {
        "name": "write_file",
        "description": "Overwrite a file's entire contents. Use only when rewriting "
        "a whole file; prefer edit_file for small changes. Allowed: root *.html and "
        "files under css/, js/, images/.",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "content": {"type": "string"},
            },
            "required": ["path", "content"],
        },
    },
    {
        "name": "save_image",
        "description": "Place an uploaded image into the site's images/ folder. "
        "Use the staging_id given to you when the user sent a photo.",
        "input_schema": {
            "type": "object",
            "properties": {
                "staging_id": {"type": "string", "description": "Id of the uploaded image"},
                "dest_path": {
                    "type": "string",
                    "description": "Destination under images/, e.g. images/batsheva-photo.jpg",
                },
            },
            "required": ["staging_id", "dest_path"],
        },
    },
    {
        "name": "rename_file",
        "description": "Rename or move a file within the site (e.g. give an uploaded "
        "image a clearer name).",
        "input_schema": {
            "type": "object",
            "properties": {
                "src": {"type": "string"},
                "dst": {"type": "string"},
            },
            "required": ["src", "dst"],
        },
    },
]


def _execute_tool(name: str, args: dict, staging: dict[str, str]) -> tuple[str, bool]:
    """Run one tool. Returns (result_text, is_error)."""
    try:
        if name == "list_files":
            return "\n".join(site_repo.list_files()), False
        if name == "read_file":
            return site_repo.read_text(args["path"]), False
        if name == "edit_file":
            n = site_repo.edit_text(args["path"], args["old_string"], args["new_string"])
            return f"Replaced {n} occurrence(s) in {args['path']}.", False
        if name == "write_file":
            site_repo.write_text(args["path"], args["content"])
            return f"Wrote {args['path']}.", False
        if name == "save_image":
            staging_path = staging.get(args["staging_id"])
            if not staging_path:
                return f"Unknown staging_id '{args['staging_id']}'.", True
            site_repo.place_image(staging_path, args["dest_path"])
            return f"Saved image to {args['dest_path']}.", False
        if name == "rename_file":
            site_repo.rename(args["src"], args["dst"])
            return f"Renamed {args['src']} -> {args['dst']}.", False
        return f"Unknown tool: {name}", True
    except Exception as exc:  # surfaced back to Claude so it can adapt
        logger.warning("Tool %s failed: %s", name, exc)
        return f"Error: {exc}", True


def _create_kwargs() -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "model": config.CLAUDE_MODEL,
        "max_tokens": config.CLAUDE_MAX_TOKENS,
        "system": [
            {"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}
        ],
        "tools": TOOLS,
    }
    if config.model_supports_thinking_effort():
        kwargs["output_config"] = {"effort": config.CLAUDE_EFFORT}
        if config.CLAUDE_THINKING == "adaptive":
            kwargs["thinking"] = {"type": "adaptive"}
    return kwargs


async def run_agent(
    messages: list[dict],
    staging: dict[str, str],
    on_status: Callable[[], Awaitable[None]] | None = None,
    max_loops: int = 12,
) -> str:
    """Drive the tool-use loop until Claude stops calling tools.

    `messages` is mutated in place so the caller can keep conversation context
    for follow-up tweaks. Returns Claude's final plain-English summary.
    """
    base = _create_kwargs()

    for _ in range(max_loops):
        if on_status:
            await on_status()
        resp = await _client.messages.create(**base, messages=messages)

        # Preserve the full assistant turn (incl. thinking/tool_use blocks) verbatim.
        messages.append({"role": "assistant", "content": resp.content})

        if resp.stop_reason != "tool_use":
            text = "\n".join(b.text for b in resp.content if b.type == "text").strip()
            return text or "Done."

        tool_results = []
        for block in resp.content:
            if block.type == "tool_use":
                result, is_error = _execute_tool(block.name, dict(block.input), staging)
                tool_results.append({
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": result or "(empty)",
                    "is_error": is_error,
                })
        messages.append({"role": "user", "content": tool_results})

    return ("I've made several changes but stopped before finishing everything — "
            "please check the preview and tell me if anything is missing.")
