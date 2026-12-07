#!/usr/bin/env python3
# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check or refresh WS Skim's shared look against a WS Hub checkout.

Compares ``ws_skim/gui/ws_style.py`` (launcher colours, fonts and sizes) with
the Hub launcher sources, and the roster's copy of ``wims.css`` with
Hub's console stylesheet.  With ``--write``, the roster CSS is updated
and the WS Skim appendix is kept.  Style constants are checked, not
rewritten (they are a curated mapping).

This is a developer tool.  Operators never need it.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ws_skim.gui import ws_style as style  # noqa: E402

# (attribute on ws_style, Hub file relative to the Hub root)
# Each value must appear as a literal in that Hub file.
LAUNCHER_CHECKS: tuple[tuple[str, str], ...] = (
    ("BG", style.HUB_LAUNCHER_APP),
    ("TITLE", style.HUB_LAUNCHER_APP),
    ("TAGLINE", style.HUB_LAUNCHER_APP),
    ("TEXT", style.HUB_LAUNCHER_APP),
    ("VALUE", style.HUB_LAUNCHER_APP),
    ("DIM", style.HUB_LAUNCHER_HOME),
    ("BANNER_DEFAULT_BG", style.HUB_LAUNCHER_APP),
    ("BANNER_DEFAULT_FG", style.HUB_LAUNCHER_APP),
    ("BANNER_OK_BG", style.HUB_LAUNCHER_APP),
    ("BANNER_OK_FG", style.HUB_LAUNCHER_APP),
    ("BANNER_WARN_BG", style.HUB_LAUNCHER_APP),
    ("BANNER_WARN_FG", style.HUB_LAUNCHER_APP),
    ("BANNER_ERR_BG", style.HUB_LAUNCHER_APP),
    ("BANNER_ERR_FG", style.HUB_LAUNCHER_APP),
    ("BANNER_BUSY_BG", style.HUB_LAUNCHER_APP),
    ("BANNER_BUSY_FG", style.HUB_LAUNCHER_APP),
    ("LEVEL_WARN", style.HUB_LAUNCHER_APP),
    ("LOG_BG", style.HUB_LAUNCHER_APP),
    ("LOG_FG", style.HUB_LAUNCHER_APP),
)

# Hub _ui_font sizes used by the launcher.
SIZE_CHECKS: tuple[tuple[str, int, str], ...] = (
    ("TITLE_PT", 16, style.HUB_LAUNCHER_APP),
    ("TAGLINE_PT", 11, style.HUB_LAUNCHER_APP),
    ("BANNER_PT", 14, style.HUB_LAUNCHER_APP),
)


_HUB_NEIGHBOUR_NAMES = ("WS-Hub", "ws-hub-ro", "ws-hub", "wims", "WIMS")


def discover_hubs(*, start: Path = ROOT) -> list[Path]:
    """Every Hub checkout sitting next to ``start`` (usually this repo)."""
    parent = start.resolve().parent
    found: list[Path] = []
    seen: set[Path] = set()
    for name in _HUB_NEIGHBOUR_NAMES:
        cand = (parent / name).resolve()
        if cand in seen:
            continue
        if (cand / style.HUB_LAUNCHER_APP).is_file():
            found.append(cand)
            seen.add(cand)
    return found


def discover_hub(explicit: Path | None, *, start: Path = ROOT) -> Path | None:
    """A Hub checkout: ``--hub``, else a neighbour of this tree."""
    if explicit is not None:
        return explicit.expanduser().resolve()
    hubs = discover_hubs(start=start)
    return hubs[0] if hubs else None


def _split_css(text: str) -> tuple[str, str]:
    """Return (Hub prefix, Skim appendix including the mark)."""
    mark = style.CSS_APPENDIX_MARK
    idx = text.find(mark)
    if idx < 0:
        return text.rstrip() + "\n", ""
    prefix = text[:idx].rstrip() + "\n"
    appendix = text[idx:]
    if not appendix.endswith("\n"):
        appendix += "\n"
    return prefix, appendix


def check_launcher(hub: Path) -> list[str]:
    """Problems with colours, fonts or sizes vs the Hub launcher sources."""
    problems: list[str] = []
    texts: dict[str, str] = {}
    for attr, rel in LAUNCHER_CHECKS:
        path = hub / rel
        if rel not in texts:
            if not path.is_file():
                problems.append(f"missing {path}")
                texts[rel] = ""
                continue
            texts[rel] = path.read_text(encoding="utf-8")
        value = getattr(style, attr)
        if str(value).lower() not in texts[rel].lower():
            problems.append(
                f"{attr}={value} not found in Hub {rel}"
            )
    # Font family names.
    app = texts.get(style.HUB_LAUNCHER_APP)
    if app is None and (hub / style.HUB_LAUNCHER_APP).is_file():
        app = (hub / style.HUB_LAUNCHER_APP).read_text(encoding="utf-8")
    if app:
        for name in style.FONT_FAMILIES:
            if f'"{name}"' not in app and f"'{name}'" not in app:
                problems.append(f'font family "{name}" not found in Hub {style.HUB_LAUNCHER_APP}')
        for attr, size, rel in SIZE_CHECKS:
            # _ui_font(16, "bold") or _ui_font(11)
            token = f"_ui_font({size}"
            if token not in (texts.get(rel) or app):
                problems.append(
                    f"{attr}={size}: no _ui_font({size} in Hub {rel}"
                )
    return problems


def check_css(hub: Path, skim_css: Path) -> list[str]:
    """Problems with the vendored console stylesheet."""
    problems: list[str] = []
    hub_css = hub / style.HUB_CONSOLE_CSS
    if not hub_css.is_file():
        return [f"missing {hub_css}"]
    if not skim_css.is_file():
        return [f"missing {skim_css}"]
    hub_text = hub_css.read_text(encoding="utf-8")
    skim_text = skim_css.read_text(encoding="utf-8")
    skim_prefix, appendix = _split_css(skim_text)
    if style.CSS_APPENDIX_MARK not in skim_text:
        problems.append(
            f"{skim_css.relative_to(ROOT)} has no {style.CSS_APPENDIX_MARK!r} mark"
        )
    elif not appendix.strip():
        problems.append("roster CSS appendix is empty")
    # Compare body of the Hub file to the Skim prefix.  Skim's copy may
    # add a one-line note under the title comment; allow that by
    # comparing from the first ":root" (or first non-comment rule).
    if _css_body(hub_text) != _css_body(skim_prefix):
        problems.append(
            f"{skim_css.relative_to(ROOT)} is behind Hub {style.HUB_CONSOLE_CSS}"
        )
    return problems


def _css_body(text: str) -> str:
    """Stylesheet from the first ``:root`` onwards, normalised newlines."""
    idx = text.find(":root")
    body = text[idx:] if idx >= 0 else text
    return body.replace("\r\n", "\n").rstrip() + "\n"


def write_css(hub: Path, skim_css: Path) -> None:
    """Copy Hub's wims.css and put the existing Skim appendix back."""
    hub_text = (hub / style.HUB_CONSOLE_CSS).read_text(encoding="utf-8")
    current = skim_css.read_text(encoding="utf-8") if skim_css.is_file() else ""
    _prefix, appendix = _split_css(current)
    if not appendix:
        appendix = (
            f"{style.CSS_APPENDIX_MARK}\n"
            "/* Skim-only rules go here. */\n"
        )
    # Keep the short "Copied into WS Skim..." note if Hub's header
    # does not already have it.
    note = " * Copied into WS Skim from WS Hub for the roster page (light theme).\n"
    if "Copied into WS Skim" not in hub_text:
        # Insert after the opening " * WS Hub" line if present.
        lines = hub_text.splitlines(keepends=True)
        out: list[str] = []
        inserted = False
        for line in lines:
            out.append(line)
            if not inserted and line.startswith(" * WS Hub"):
                out.append(note)
                inserted = True
        hub_text = "".join(out)
    text = hub_text.rstrip() + "\n\n" + appendix.lstrip("\n")
    if not text.endswith("\n"):
        text += "\n"
    skim_css.write_text(text, encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check or refresh WS Skim's shared look against a WS Hub checkout."
    )
    parser.add_argument(
        "--hub",
        type=Path,
        help="Path to a WS Hub checkout (otherwise a neighbour of this tree is used).",
    )
    parser.add_argument(
        "--write",
        action="store_true",
        help="Update the roster copy of wims.css from Hub; keep the Skim appendix.",
    )
    args = parser.parse_args(argv)
    hub = discover_hub(args.hub)
    if hub is None:
        print(
            "No WS Hub checkout found. Pass --hub pointing at a clone of "
            "https://github.com/wa1hco/WS-Hub.",
            file=sys.stderr,
        )
        return 2
    if not (hub / style.HUB_LAUNCHER_APP).is_file():
        print(f"Not a WS Hub checkout: {hub}", file=sys.stderr)
        return 2

    skim_css = ROOT / style.SKIM_CONSOLE_CSS
    problems = check_launcher(hub)
    if args.write:
        write_css(hub, skim_css)
        print(f"updated {skim_css.relative_to(ROOT)} from {hub / style.HUB_CONSOLE_CSS}")
    problems.extend(check_css(hub, skim_css))
    if problems:
        print(f"Against {hub}:", file=sys.stderr)
        for item in problems:
            print(f"  {item}", file=sys.stderr)
        return 1
    print(f"WS Skim look matches {hub}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
