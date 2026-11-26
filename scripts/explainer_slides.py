#!/usr/bin/env python3
"""Render the explainer slides (1920x1080 PNG) for the LinkedIn video."""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

W, H = 1920, 1080
BG = "#0B0F14"
FG = "#E6EDF3"
MUTED = "#8B949E"
ACCENT = "#3FB950"
CYAN = "#58A6FF"

FONT_DIR = Path("/usr/share/fonts/truetype/dejavu")
REG = FONT_DIR / "DejaVuSans.ttf"
BOLD = FONT_DIR / "DejaVuSans-Bold.ttf"


def font(path: Path, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(path), size)


def wrap(draw: ImageDraw.ImageDraw, text: str, fnt, width: int) -> list[str]:
    words, lines, line = text.split(), [], ""
    for word in words:
        candidate = f"{line} {word}".strip()
        if draw.textlength(candidate, font=fnt) <= width:
            line = candidate
        else:
            if line:
                lines.append(line)
            line = word
    if line:
        lines.append(line)
    return lines


def base(draw: ImageDraw.ImageDraw, label: str, number: str) -> None:
    draw.rectangle([0, 0, W, H], fill=BG)
    draw.rectangle([0, 0, W, 6], fill=ACCENT)
    draw.text((120, 84), label.upper(), font=font(BOLD, 24), fill=MUTED)
    draw.rectangle([120, 124, 200, 128], fill=ACCENT)
    draw.text((W - 140, H - 80), number, font=font(REG, 24), fill=MUTED)


def title_slide(path: Path) -> None:
    img = Image.new("RGB", (W, H), BG)
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, W, 8], fill=ACCENT)
    draw.text((120, 250), "CareerPilot AI", font=font(BOLD, 132), fill=FG)
    draw.text((124, 420), "A local job-search pipeline that shows its work.",
              font=font(REG, 46), fill=CYAN)
    draw.text((124, 500), "Discover  ·  Match  ·  Apply (gated)  ·  Track  ·  Digest",
              font=font(REG, 34), fill=MUTED)
    draw.rectangle([124, 620, 200, 626], fill=ACCENT)
    draw.text((124, 660), "30-second offline demo at the end — real CLI, sample data.",
              font=font(REG, 28), fill=MUTED)
    img.save(path)


def bullets_slide(path: Path, label: str, title: str, items: list[str],
                  number: str, title_size: int = 76) -> None:
    img = Image.new("RGB", (W, H), BG)
    draw = ImageDraw.Draw(img)
    base(draw, label, number)
    draw.text((120, 190), title, font=font(BOLD, title_size), fill=FG)
    y = 340
    for item in items:
        draw.rectangle([124, y + 16, 140, y + 32], fill=ACCENT)
        lines = wrap(draw, item, font(REG, 42), W - 320)
        for i, line in enumerate(lines):
            draw.text((176, y), line, font=font(REG, 42), fill=FG if i == 0 else MUTED)
            y += 58
        y += 26
    img.save(path)


def end_slide(path: Path) -> None:
    img = Image.new("RGB", (W, H), BG)
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, W, 8], fill=ACCENT)
    draw.text((120, 220), "758 offline tests.", font=font(BOLD, 104), fill=FG)
    draw.text((120, 360), "Public forms only  ·  published emails only  ·  human tick for captchas",
              font=font(REG, 40), fill=CYAN)
    draw.text((120, 470), "Code is private for now — happy to walk through the design.",
              font=font(REG, 36), fill=MUTED)
    draw.text((120, 640), "github.com/ANKIT48274/careerpilot-ai",
              font=font(BOLD, 40), fill=ACCENT)
    img.save(path)


def main(out_dir: Path) -> int:
    out_dir.mkdir(parents=True, exist_ok=True)
    title_slide(out_dir / "s1.png")
    bullets_slide(out_dir / "s2.png", "What it does", "What it actually does", [
        "Discovers public postings: 10 sources, 38 boards and alert feeds.",
        "Scores each role with an explainable breakdown — not an ATS guess.",
        "Sends an email application only to an address the posting publishes.",
        "Fills public ATS forms: Greenhouse, Lever, Ashby, Workable.",
        "Tracks every application, follow-up and submission evidence.",
        "Sends a daily digest to my own WhatsApp — text and apply links.",
    ], "01 / 05")
    bullets_slide(out_dir / "s3.png", "The gates", "The part that matters: gates", [
        "Published address or supported public form — nothing is guessed.",
        "One application per job, a daily limit and a retry cooldown.",
        "Captcha? A human ticks it. Never solved, never bypassed.",
        "Missing answer? The attempt stops and reports the exact gap.",
        "APPLIED only after the employer confirms it.",
    ], "02 / 05")
    bullets_slide(out_dir / "s4.png", "Every day", "Every day, when the laptop is on", [
        "Hourly check; a full run starts once 24 hours have passed.",
        "Scan, score, apply, then build the digest from database facts.",
        "Plain-text digest to my own number: jobs, scores, apply links.",
        "A failed run is recorded and retried on the next tick.",
    ], "03 / 05")
    bullets_slide(out_dir / "s5.png", "Boundaries", "What it does not do", [
        "No scraping of restricted platforms.",
        "No login-portal automation: Naukri, LinkedIn Easy Apply, Indeed, Workday.",
        "No captcha solving or farming.",
        "No invented numbers, dates, tools or answers.",
        "No resume generation — that is a separate, manual harness.",
    ], "04 / 05")
    end_slide(out_dir / "s6.png")
    print(out_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/tmp/explainer")))
