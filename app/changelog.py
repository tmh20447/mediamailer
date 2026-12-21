"""CHANGELOG.md as data for the What's new page."""
import os
import re

from markupsafe import Markup, escape

from . import db

PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "CHANGELOG.md")


def inline(text: str) -> Markup:
    out = str(escape(text))
    out = re.sub(r"`([^`]+)`", r"<code>\1</code>", out)
    out = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", out)
    out = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r'<a href="\2" target="_blank" rel="noopener">\1</a>', out)
    return Markup(out)


def releases(path: str = PATH) -> list[dict]:
    """[{version, date, intro, groups: [{title, items: [{html, sub: [html]}]}]}], newest first."""
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return []
    out: list[dict] = []
    for line in lines:
        head = re.match(r"## \[([^\]]+)\](?:\s*-\s*(\S+))?", line)
        if head:
            out.append({"version": head[1], "date": head[2] or "", "intro": [], "groups": []})
            continue
        if not out or not line.strip():
            continue
        rel = out[-1]
        if line.startswith("### "):
            rel["groups"].append({"title": line[4:].strip(), "items": []})
        elif re.match(r"\s*- ", line):
            if not rel["groups"]:
                rel["groups"].append({"title": "", "items": []})
            items, html = rel["groups"][-1]["items"], inline(line.strip()[2:])
            if line.startswith(" ") and items:
                items[-1]["sub"].append(html)
            else:
                items.append({"html": html, "sub": []})
        elif not rel["groups"]:
            rel["intro"].append(inline(line.strip()))
    return out


def _key(username: str) -> str:
    return f"seen_version:{username.lower()}"


def mark_seen(username: str) -> None:
    """This person is up to date with the newest version's notes."""
    rels = releases()
    if username and rels:
        db.poster_set(_key(username), rels[0]["version"])


def unseen(username: str | None) -> list[dict]:
    """Every version newer than the one this person last saw notes for, newest
    first. Just the newest if there's no record, as when updating to the first
    version that keeps one."""
    rels = releases()
    if not username or not rels:
        return []
    seen = db.poster_get(_key(username))
    versions = [r["version"] for r in rels]
    return rels[:versions.index(seen)] if seen in versions else rels[:1]
