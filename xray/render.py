"""Marker under quoted words + risk stamp (CLAUDE.md §13).

* `render(image, prediction, words, text=None, note=None)` – screenshot / photo: a paper band is added on top
  (so the stamp never hides the evidence), quotes are highlighted with #FFE14D at ~60 %.
* `text_card(text)` – "paper" card for plain text / voice transcripts; returns `(image, words)` for `render`.

Markers are drawn **only** for quotes of a prediction that passes `adal validate` (exact substrings of `text`).
"""
from __future__ import annotations

import datetime as dt
import os
import re
from functools import lru_cache
from typing import Optional

from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageStat

from adal.config import env
from adal.evidence import check_prediction
from adal.io import warn

PAPER = (244, 239, 230)        # #F4EFE6
INK = (27, 27, 31)             # #1B1B1F
MARK = (255, 225, 77)          # #FFE14D
MARK_ALPHA = 0.6
STAMP_ANGLE = 8                # PIL: positive = counter-clockwise ≙ CSS rotate(-8deg)

# TODO(kk-review): Kazakh stamp texts to be checked by a native speaker.
STAMPS = {
    "red": ((200, 16, 46), "РАЗРЕШЕНИЯ НЕТ", "РҰҚСАТ ЖОҚ"),
    "yellow": ((217, 142, 4), "ПРОВЕРЬТЕ", "ТЕКСЕРІҢІЗ"),
    "green": ((31, 122, 77), "ОСНОВАНИЕ ПОДТВЕРЖДЕНО", "НЕГІЗ РАСТАЛДЫ"),
    "insufficient_data": ((29, 78, 137), "УТОЧНИТЕ ДАННЫЕ", "ДЕРЕКТЕРДІ НАҚТЫЛАҢЫЗ"),
    "not_applicable": ((122, 122, 122), "ДОМ ВВЕДЁН", "ҮЙ ПАЙДАЛАНУҒА БЕРІЛДІ"),
}

# §17.4 contract stamp: the TYPE of the document, never an assessment → one neutral ink colour for every type.
CONTRACT_INK = (46, 58, 135)    # #2E3A87
CONTRACT_STAMPS = {   # TODO(kk-review)
    "equity_participation": (CONTRACT_INK, "ДОГОВОР ДОЛЕВОГО УЧАСТИЯ", "ҮЛЕСТІК ҚАТЫСУ ШАРТЫ"),
    "preliminary_sale": (CONTRACT_INK, "ПРЕДВАРИТЕЛЬНЫЙ ДОГОВОР", "АЛДЫН АЛА ШАРТ"),
    "booking": (CONTRACT_INK, "ДОГОВОР БРОНИРОВАНИЯ", "БРОНДАУ ШАРТЫ"),
    "investment_or_share": (CONTRACT_INK, "ИНВЕСТИЦИОННЫЙ / ПАЕВОЙ", "ИНВЕСТИЦИЯЛЫҚ / ПАЙЛЫҚ"),
    "sale": (CONTRACT_INK, "КУПЛЯ-ПРОДАЖА ГОТОВОГО ЖИЛЬЯ", "ДАЙЫН ҮЙДІ САТЫП АЛУ-САТУ"),
    "unknown": (CONTRACT_INK, "ТИП НЕ ОПРЕДЕЛЁН", "ТҮРІ АНЫҚТАЛМАДЫ"),
}

# fonts with Cyrillic + Kazakh letters (ә ғ қ ң ө ұ ү һ і); Docker: fonts-dejavu-core
FONT_CANDIDATES = {
    "stamp": ["/usr/share/fonts/truetype/dejavu/DejaVuSansCondensed-Bold.ttf",
              "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
              "/System/Library/Fonts/Supplemental/Arial Narrow Bold.ttf",
              "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
              "C:/Windows/Fonts/arialnb.ttf", "C:/Windows/Fonts/arialbd.ttf"],
    "body": ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
             "/System/Library/Fonts/Supplemental/Arial.ttf",
             "/Library/Fonts/Arial Unicode.ttf", "C:/Windows/Fonts/arial.ttf"],
    "mono": ["/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
             "/System/Library/Fonts/Supplemental/Courier New.ttf",
             "/System/Library/Fonts/Menlo.ttc", "C:/Windows/Fonts/consola.ttf"],
}


KK_SAMPLE = "АаӘәҒғҚқҢңӨөҰұҮүҺһІіЁё"


def covers(f: ImageFont.FreeTypeFont, sample: str = KK_SAMPLE) -> bool:
    """True if every letter of `sample` has a real glyph (not the .notdef box)."""
    def glyph(ch: str) -> bytes:
        im = Image.new("L", (f.size * 2, f.size * 2))
        ImageDraw.Draw(im).text((0, 0), ch, font=f, fill=255)
        return im.tobytes()
    try:
        notdef = glyph("\U000F0000")
        return all(glyph(ch) != notdef for ch in set(sample) if not ch.isspace())
    except Exception:  # noqa: BLE001
        return False


@lru_cache(maxsize=64)
def font(kind: str, size: int) -> ImageFont.FreeTypeFont:
    """First candidate font that has all Kazakh + Russian letters (Arial Narrow, e.g., lacks Ұ Қ)."""
    own = env(f"ADAL_FONT_{kind.upper()}")
    paths = ([own] if own else []) + FONT_CANDIDATES[kind]
    if kind != "body":
        paths += FONT_CANDIDATES["body"]
    for path in paths:
        if path and os.path.exists(path):
            f = ImageFont.truetype(path, size)
            if covers(f):
                return f
    warn(f"render: no {kind} font with Kazakh letters found; install fonts-dejavu-core or set ADAL_FONT_{kind.upper()}")
    return ImageFont.load_default(size=size)


# ---------------------------------------------------------------------------------------------- quotes
def quote_spans(prediction: dict, text: str) -> list[tuple[int, int]]:
    """Char spans of the text-evidence quotes; empty if the prediction fails validation."""
    errs = check_prediction(prediction, text)
    if errs:
        warn("render: prediction does not pass validate, no markers drawn: " + "; ".join(errs[:3]))
        return []
    spans = []
    for e in prediction.get("evidence") or []:
        if e.get("type") != "text":
            continue
        q = e["quote"]
        i = text.find(q)
        if i >= 0 and (i, i + len(q)) not in spans:
            spans.append((i, i + len(q)))
    return spans


def marked_boxes(words: list[dict], spans: list[tuple[int, int]]) -> list[tuple[int, int, int, int]]:
    """One box per (span, line): words overlapping a span, merged along the line (covers the spaces too)."""
    boxes = []
    for a, b in spans:
        per_line: dict[int, list] = {}
        for w in words:
            cs, ce = w["char_start"], w["char_end"]
            if cs < b and ce > a:
                x0, y0, x1, y1 = w["bbox"]
                n = max(1, ce - cs)  # partial overlap ("тенге." vs quote "тенге"): cut proportionally
                bb = (x0 + (x1 - x0) * (max(a, cs) - cs) / n, y0, x0 + (x1 - x0) * (min(b, ce) - cs) / n, y1)
                per_line.setdefault(w.get("line", 0), []).append(bb)
        for bbs in per_line.values():
            boxes.append((int(min(x[0] for x in bbs)), int(min(x[1] for x in bbs)),
                          int(max(x[2] for x in bbs)), int(max(x[3] for x in bbs))))
    return boxes


def draw_markers(img: Image.Image, boxes) -> Image.Image:
    """Highlighter: multiply-blend keeps dark text readable; on dark backgrounds – plain alpha overlay."""
    if not boxes:
        return img
    img = img.convert("RGB")
    layer = Image.new("RGB", img.size, "white")
    over = Image.new("RGBA", img.size, (0, 0, 0, 0))
    dl, do = ImageDraw.Draw(layer), ImageDraw.Draw(over)
    gray = img.convert("L")
    for x0, y0, x1, y1 in boxes:
        h = y1 - y0
        px, py = max(2, h // 6), max(1, h // 8)
        r = (max(0, x0 - px), max(0, y0 - py), min(img.width, x1 + px), min(img.height, y1 + py))
        mean = ImageStat.Stat(gray.crop(r)).mean[0]
        if mean < 110:  # dark theme screenshot
            do.rectangle(r, fill=MARK + (int(255 * 0.45),))
        else:
            dl.rectangle(r, fill=MARK)
    mult = ImageChops.multiply(img, layer)
    out = Image.blend(img, mult, MARK_ALPHA)
    return Image.alpha_composite(out.convert("RGBA"), over).convert("RGB")


# ---------------------------------------------------------------------------------------------- stamp
def _fit(draw: ImageDraw.ImageDraw, s: str, kind: str, max_w: int, start: int) -> ImageFont.FreeTypeFont:
    size = start
    while size > 8:
        f = font(kind, size)
        if draw.textlength(s, font=f) <= max_w:
            return f
        size -= 2
    return font(kind, 8)


def stamp(risk: str, note: Optional[str] = None, width: int = 460, spec: Optional[tuple] = None) -> Image.Image:
    """RGBA stamp: double frame, two lines (ru / kk), small note (source_ref · record date), rotated.
    `spec` = (color, ru, kk) overrides the risk stamp (contract type stamp, §17.4)."""
    color, ru, kk = spec or STAMPS.get(risk, STAMPS["insufficient_data"])
    w = width
    h = int(w * (0.42 if note else 0.36))
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    o = max(4, w // 70)                         # outer frame width
    d.rounded_rectangle((o, o, w - o, h - o), radius=w // 28, outline=color + (255,), width=o)
    g = o * 3
    d.rounded_rectangle((g, g, w - g, h - g), radius=w // 40, outline=color + (255,), width=max(2, o // 2))
    inner_w = w - 2 * g - 2 * o
    f1 = _fit(d, ru, "stamp", inner_w, int(h * 0.30))
    f2 = _fit(d, kk, "stamp", inner_w, int(h * 0.20))
    lines = [(ru, f1), (kk, f2)]
    if note:
        lines.append((note, _fit(d, note, "mono", inner_w, int(h * 0.11))))
    heights = [d.textbbox((0, 0), s, font=f)[3] - d.textbbox((0, 0), s, font=f)[1] for s, f in lines]
    gap = int(h * 0.05)
    y = (h - sum(heights) - gap * (len(lines) - 1)) // 2
    for (s, f), lh in zip(lines, heights):
        top = d.textbbox((0, 0), s, font=f)[1]
        d.text(((w - d.textlength(s, font=f)) / 2, y - top), s, font=f, fill=color + (255,))
        y += lh + gap
    # ink texture: random speckles so the stamp looks pressed, not printed
    noise = Image.effect_noise((w, h), 64).point(lambda v: 0 if v < 40 else 255)
    alpha = ImageChops.multiply(im.getchannel("A"), noise).point(lambda v: int(v * 0.9))
    im.putalpha(alpha)
    return im.rotate(STAMP_ANGLE, expand=True, resample=Image.BICUBIC)


def stamp_note(prediction: dict, record_date: Optional[dt.date] = None) -> Optional[str]:
    src = next((e.get("source_ref") for e in prediction.get("evidence") or [] if e.get("source_ref")), None)
    src = src or prediction.get("_source_ref")
    if not src and not record_date:
        return None
    parts = [p for p in (src, record_date.strftime("%d.%m.%Y") if record_date else None) if p]
    return " · ".join(parts)


# ---------------------------------------------------------------------------------------------- compose
def _band(width: int, risk: str, note: Optional[str], caption: Optional[str],
          spec: Optional[tuple] = None) -> tuple[Image.Image, Image.Image]:
    sw = max(240, min(900, int(width * 0.42)))
    st = stamp(risk, note, sw, spec)
    band_h = int(st.height * 0.82)
    band = Image.new("RGB", (width, band_h), PAPER)
    d = ImageDraw.Draw(band)
    m = max(12, width // 40)
    f = font("mono", max(12, width // 45))
    d.text((m, m), "ADAL BASPANA · РЕНТГЕН СДЕЛКИ", font=f, fill=INK)
    if caption:
        fc = _fit(d, caption, "body", width - sw - 3 * m, max(14, width // 32))
        d.text((m, m + int(f.size * 1.8)), caption, font=fc, fill=INK)
    d.line((0, band_h - 1, width, band_h - 1), fill=(200, 192, 178), width=2)
    return band, st


def render(image: Image.Image, prediction: dict, words: list[dict], text: Optional[str] = None,
           note: Optional[str] = None, caption: Optional[str] = None, band: bool = True,
           spans: Optional[list[tuple[int, int]]] = None, stamp_spec: Optional[tuple] = None) -> Image.Image:
    """`spans` (already validated quote spans) replace the prediction's quotes – used by the contract check."""
    from .ocr import join_words
    if text is None:
        text = join_words([dict(w) for w in words])
    if spans is None:
        spans = quote_spans(prediction, text)
    img = draw_markers(image.convert("RGB"), marked_boxes(words, spans))
    risk = prediction.get("risk", "insufficient_data")
    note = note if note is not None else stamp_note(prediction)
    if not band:
        st = stamp(risk, note, max(240, min(900, int(img.width * 0.42))), stamp_spec)
        out = img.convert("RGBA")
        m = max(8, img.width // 40)
        out.alpha_composite(st, (max(0, img.width - st.width - m), m))
        return out.convert("RGB")
    top, st = _band(img.width, risk, note, caption, stamp_spec)
    out = Image.new("RGBA", (img.width, top.height + img.height), PAPER + (255,))
    out.paste(top, (0, 0))
    out.paste(img, (0, top.height))
    m = max(8, img.width // 40)
    out.alpha_composite(st, (max(0, img.width - st.width - m), max(0, top.height - int(st.height * 0.92))))
    return out.convert("RGB")


_TOKEN = re.compile(r"\S+")


def text_card(text: str, width: int = 1080, title: Optional[str] = None) -> tuple[Image.Image, list[dict]]:
    """Lay out `text` on paper; word char offsets point into the ORIGINAL `text` (quotes map 1:1)."""
    pad = width // 16
    f = font("body", max(16, width // 32))
    lh = int(f.size * 1.5)
    probe = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    space = probe.textlength(" ", font=f)
    words, x, line = [], pad, 0
    top0 = pad + (int(f.size * 1.6) if title else 0)
    for para_i, para in enumerate(text.split("\n")):
        if para_i:
            line += 1
            x = pad
        base = sum(len(p) + 1 for p in text.split("\n")[:para_i])
        for m in _TOKEN.finditer(para):
            tw = probe.textlength(m.group(), font=f)
            if x > pad and x + tw > width - pad:
                line += 1
                x = pad
            y = top0 + line * lh
            words.append({"text": m.group(), "char_start": base + m.start(), "char_end": base + m.end(),
                          "line": line, "conf": 100.0,
                          "bbox": [int(x), int(y), int(x + tw), int(y + f.size * 1.15)]})
            x += tw + space
    height = top0 + (line + 1) * lh + pad
    img = Image.new("RGB", (width, height), PAPER)
    d = ImageDraw.Draw(img)
    if title:
        d.text((pad, pad), title, font=font("mono", max(12, width // 48)), fill=(90, 86, 80))
    for w in words:
        d.text((w["bbox"][0], w["bbox"][1]), w["text"], font=f, fill=INK)
    return img, words
