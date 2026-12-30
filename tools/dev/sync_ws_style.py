#!/usr/bin/env python3
# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check or refresh WS Skim's shared look against a WS Hub checkout.

Compares ``ws_skim/gui/ws_style.py`` (launcher colours, fonts and sizes) with
the Hub launcher sources.  Style constants are checked, not rewritten
(they are a curated mapping).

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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check or refresh WS Skim's shared look against a WS Hub checkout."
    )
    parser.add_argument(
        "--hub",
        type=Path,
        help="Path to a WS Hub checkout (otherwise a neighbour of this tree is used).",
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

    problems = check_launcher(hub)
    if problems:
        print(f"Against {hub}:", file=sys.stderr)
        for item in problems:
            print(f"  {item}", file=sys.stderr)
        return 1
    print(f"WS Skim look matches {hub}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
