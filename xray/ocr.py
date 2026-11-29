"""OCR with words, bboxes and char offsets into the joined text (CLAUDE.md §13).

`ocr(image) -> (text, words)`; every word is
`{"text", "bbox": [x0, y0, x1, y1], "char_start", "char_end", "line", "conf"}` and
`text[w["char_start"]:w["char_end"]] == w["text"]`. Words on one line are joined by a space, lines by "\n".
"""
from __future__ import annotations

import io
import re
from typing import Optional, Union

from PIL import Image, ImageOps

from adal.config import env

DEFAULT_LANG = "kaz+rus+eng"
MIN_SIDE = 1400          # small screenshots are upscaled before OCR; bboxes are mapped back
_LETTER = re.compile(r"[^\W\d_]", re.UNICODE)


class OCRUnavailable(RuntimeError):
    pass


def load_image(src: Union[str, bytes, Image.Image]) -> Image.Image:
    if isinstance(src, Image.Image):
        img = src
    elif isinstance(src, (bytes, bytearray)):
        img = Image.open(io.BytesIO(src))
    else:
        img = Image.open(src)
    img = ImageOps.exif_transpose(img)
    return img.convert("RGB")


def available_lang(wanted: str) -> str:
    """Keep only the installed tesseract languages (kaz/rus may be absent on a dev machine)."""
    import pytesseract
    try:
        have = set(pytesseract.get_languages(config=""))
    except Exception as e:  # noqa: BLE001
        raise OCRUnavailable(f"tesseract is not available: {e}") from e
    langs = [x for x in wanted.split("+") if x in have]
    if not langs:
        langs = ["eng"] if "eng" in have else sorted(have)[:1]
    if not langs:
        raise OCRUnavailable("tesseract has no languages installed")
    return "+".join(langs)


def join_words(words: list[dict]) -> str:
    """Rebuild the OCR text from words and (re)assign char offsets. Same rule as in `ocr`."""
    parts: list[str] = []
    pos = 0
    prev_line = None
    for w in words:
        if prev_line is not None:
            sep = " " if w["line"] == prev_line else "\n"
            parts.append(sep)
            pos += 1
        w["char_start"] = pos
        parts.append(w["text"])
        pos += len(w["text"])
        w["char_end"] = pos
        prev_line = w["line"]
    return "".join(parts)


def ocr(image: Union[str, bytes, Image.Image], lang: Optional[str] = None) -> tuple[str, list[dict]]:
    import pytesseract
    img = load_image(image)
    lang = available_lang(lang or env("OCR_LANG") or DEFAULT_LANG)
    scale = 1.0
    if min(img.size) < MIN_SIDE:
        scale = min(3.0, MIN_SIDE / min(img.size))
    work = img.resize((round(img.width * scale), round(img.height * scale)), Image.LANCZOS) if scale != 1 else img
    work = ImageOps.grayscale(work)
    try:
        d = pytesseract.image_to_data(work, lang=lang, config="--psm 3", output_type=pytesseract.Output.DICT)
    except Exception as e:  # noqa: BLE001
        raise OCRUnavailable(f"tesseract failed: {e}") from e
    words = []
    line_ids: dict[tuple, int] = {}
    for i, t in enumerate(d["text"]):
        t = (t or "").strip()
        if not t:
            continue
        key = (d["block_num"][i], d["par_num"][i], d["line_num"][i])
        line = line_ids.setdefault(key, len(line_ids))
        x, y, w, h = d["left"][i], d["top"][i], d["width"][i], d["height"][i]
        words.append({
            "text": t,
            "bbox": [round(x / scale), round(y / scale), round((x + w) / scale), round((y + h) / scale)],
            "line": line,
            "conf": float(d["conf"][i]),
        })
    text = join_words(words)
    return text, words


# ---------------------------------------------------------------------------- §17.4 PDF (several pages)
MAX_PDF_PAGES = 10
PDF_DPI = 200
PAGE_SEP = "\n\n"


def is_pdf(data: bytes) -> bool:
    return data[:5] == b"%PDF-"


def pdf_pages(data: bytes, dpi: int = PDF_DPI, max_pages: int = MAX_PDF_PAGES) -> list[Image.Image]:
    """PDF → page images (pdf2image + poppler-utils). Only the first `max_pages` pages."""
    try:
        from pdf2image import convert_from_bytes
        from pdf2image.exceptions import PDFInfoNotInstalledError, PDFPageCountError, PDFSyntaxError
    except ImportError as e:
        raise OCRUnavailable("pdf2image is not installed") from e
    try:
        pages = convert_from_bytes(data, dpi=dpi, first_page=1, last_page=max_pages)
    except PDFInfoNotInstalledError as e:
        raise OCRUnavailable("poppler-utils is not installed (PDF)") from e
    except (PDFPageCountError, PDFSyntaxError) as e:
        raise ValueError(f"broken PDF: {e}") from e
    return [p.convert("RGB") for p in pages]


def ocr_pages(images: list[Image.Image], lang: Optional[str] = None) -> tuple[str, list[list[dict]]]:
    """OCR every page; pages are joined by PAGE_SEP, word offsets point into the joined text."""
    parts, per_page, pos = [], [], 0
    for i, img in enumerate(images):
        if i:
            parts.append(PAGE_SEP)
            pos += len(PAGE_SEP)
        t, ws = ocr(img, lang)
        for w in ws:
            w["char_start"] += pos
            w["char_end"] += pos
            w["page"] = i
        parts.append(t)
        pos += len(t)
        per_page.append(ws)
    return "".join(parts), per_page


def quality(text: str, words: list[dict]) -> float:
    """0..1: share of letter-heavy words weighted by tesseract confidence. < 0.45 ≈ garbage."""
    if not words:
        return 0.0
    good = 0.0
    for w in words:
        t = w["text"]
        letters = len(_LETTER.findall(t))
        digits = sum(ch.isdigit() for ch in t)
        sane = (letters + digits) / max(1, len(t))
        good += sane * max(0.0, min(100.0, w.get("conf", 100.0))) / 100
    return good / len(words)


def is_garbage(text: str, words: list[dict]) -> bool:
    return len(text.strip()) < 15 or quality(text, words) < float(env("OCR_MIN_QUALITY") or 0.45)
