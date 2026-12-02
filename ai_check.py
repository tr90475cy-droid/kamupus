
"""
ai_check.py — Screening bot for student IDs and admission letters.

What this module does:
1. Detects whether an uploaded image/document shows signs of being AI-generated
   or synthetically/digitally manipulated (`analyze_image` and AI-gen heuristics).
2. Extracts text from images or PDFs (`pytesseract` / `pdfplumber` / `pypdf` if
   installed, with clean graceful fallbacks when optional packages aren't present).
3. Matches the extracted document text against the student's submitted full legal
   name and matriculation number (`screen_verification_doc`), returning a clear
   `passed`, `reason`, `ai_score`, `flags`, and structured breakdown so both the
   student and the human admin see why a submission passed screening or was
   declined.

Note: `screen_verification_doc` never auto-approves a student on its own —
even when `passed` is True, the submission stays in `pending` status in `app.py`
until the human admin approves it.
"""

import math
import os
import re
from typing import Any, Dict, List, Optional, Tuple

try:
    from PIL import Image, ImageChops, ImageFilter, ImageStat
except ImportError:  # pragma: no cover
    Image = None  # type: ignore

try:
    import pytesseract
except ImportError:  # pragma: no cover
    pytesseract = None  # type: ignore

try:
    import pdfplumber
except ImportError:  # pragma: no cover
    pdfplumber = None  # type: ignore


def _normalize_alnum(text: str) -> str:
    """Uppercase alphanumeric-only string for forgiving matric/code matching."""
    return re.sub(r"[^A-Z0-9]+", "", (text or "").upper())


def _normalize_name_tokens(name: str) -> List[str]:
    """Return meaningful lowercase name tokens (length >= 2)."""
    cleaned = re.sub(r"[^A-Za-z\s'-]+", " ", (name or "").strip())
    tokens = [t.lower().strip("'-") for t in cleaned.split() if len(t.strip("'-")) >= 2]
    return tokens


def _extract_pdf_text(path: str) -> str:
    """Best-effort text extraction from PDF files without requiring heavy binaries."""
    chunks: List[str] = []

    if pdfplumber is not None:
        try:
            with pdfplumber.open(path) as pdf:
                for page in pdf.pages[:5]:
                    txt = page.extract_text() or ""
                    if txt.strip():
                        chunks.append(txt)
            if chunks:
                return "\n".join(chunks)
        except Exception:
            pass

    try:
        with open(path, "rb") as fh:
            raw = fh.read()
        # Extract printable ASCII runs as a lightweight fallback
        runs = re.findall(rb"[ -~]{4,}", raw)
        if runs:
            return "\n".join(r.decode("latin-1", errors="ignore") for r in runs)
    except Exception:
        pass

    return ""


def _extract_image_text(img: "Image.Image") -> str:
    """Run OCR on a PIL Image if pytesseract is installed."""
    if pytesseract is None:
        return ""
    try:
        gray = img.convert("L")
        return pytesseract.image_to_string(gray) or ""
    except Exception:
        return ""


def extract_document_text(path: str) -> str:
    """Extract text from an uploaded student ID, admission letter, or PDF."""
    if not path or not os.path.exists(path):
        return ""

    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        return _extract_pdf_text(path)

    if Image is None:
        return ""

    try:
        with Image.open(path) as img:
            return _extract_image_text(img)
    except Exception:
        return ""


def _ai_generation_score_and_flags(path: str) -> Tuple[float, List[str]]:
    """Heuristic + metadata check for AI-generated or digitally altered images.

    Returns `(score_0_to_100, flags)` where higher scores mean stronger AI/synthetic
    or editing signals.
    """
    flags: List[str] = []
    score = 0.0

    if not path or not os.path.exists(path):
        return 0.0, flags

    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        return 0.0, flags

    if Image is None:
        return 0.0, flags

    try:
        with Image.open(path) as orig:
            info = orig.info or {}
            # 1. Check metadata for common AI generators / editors
            meta_blob = " ".join(
                f"{k}:{v}" for k, v in info.items()
                if isinstance(k, str) and isinstance(v, (str, int, float))
            ).lower()
            ai_markers = (
                "midjourney", "dall-e", "dalle", "stable diffusion",
                "comfyui", "automatic1111", "invokeai", "firefly",
                "adobe firefly", "ideogram", "flux", "bing image creator",
                "ai generated", "ai-generated", "synthetic",
            )
            if any(m in meta_blob for m in ai_markers):
                score += 55.0
                flags.append("ai_metadata_detected")

            # 2. Analyze visual smoothness & frequency/noise characteristics on RGB
            rgb = orig.convert("RGB")
            w, h = rgb.size
            if w < 120 or h < 120:
                flags.append("low_resolution")
                score += 10.0

            # Resize large images for fast deterministic statistical analysis
            max_dim = 640
            if max(w, h) > max_dim:
                scale = max_dim / float(max(w, h))
                rgb_small = rgb.resize(
                    (max(1, int(w * scale)), max(1, int(h * scale))),
                    Image.Resampling.BILINEAR,
                )
            else:
                rgb_small = rgb

            # High-frequency detail / edge ratio via FIND_EDGES
            edges = rgb_small.filter(ImageFilter.FIND_EDGES)
            edge_stat = ImageStat.Stat(edges)
            mean_edge = sum(edge_stat.mean) / 3.0

            # Smoothness / local contrast check
            smooth = rgb_small.filter(ImageFilter.SMOOTH_MORE)
            diff_smooth = ImageChops.difference(rgb_small, smooth)
            diff_stat = ImageStat.Stat(diff_smooth)
            mean_diff = sum(diff_stat.mean) / 3.0

            # Very low micro-texture with clean contrast can indicate synthetic/over-smoothed art
            if mean_diff < 1.35 and mean_edge > 14.0:
                score += 22.0
                flags.append("over_smooth_synthetic_texture")

            # Check for JPEG Error Level Analysis (ELA) anomalies when JPEG
            if ext in (".jpg", ".jpeg"):
                buf_path = f"{path}.ela_tmp.jpg"
                try:
                    rgb.save(buf_path, "JPEG", quality=90)
                    with Image.open(buf_path) as recomp:
                        ela = ImageChops.difference(rgb, recomp.convert("RGB"))
                        ela_stat = ImageStat.Stat(ela)
                        max_ela = max(ela_stat.stddev or [0.0])
                        if max_ela > 24.0:
                            score += 15.0
                            flags.append("jpeg_compression_inconsistency")
                finally:
                    try:
                        if os.path.exists(buf_path):
                            os.remove(buf_path)
                    except OSError:
                        pass

    except Exception as exc:
        flags.append(f"image_check_error:{type(exc).__name__}")

    clamped = max(0.0, min(100.0, round(score, 1)))
    return clamped, flags


def analyze_image(path: str) -> Tuple[float, List[str]]:
    """Backward-compatible helper expected by `app.py`: returns `(score, flags)`."""
    return _ai_generation_score_and_flags(path)


def _match_matric(doc_text: str, matric_no: str) -> Tuple[bool, str]:
    """Check whether `matric_no` appears in `doc_text`."""
    target_clean = (matric_no or "").strip()
    target_norm = _normalize_alnum(target_clean)
    if not target_norm:
        return False, "No matriculation number was provided."

    doc_norm = _normalize_alnum(doc_text)
    if not doc_norm:
        return False, (
            "Could not read readable text from the document. "
            "Upload a clearer photo or scan showing your matric number and name."
        )

    if target_norm in doc_norm:
        return True, f"Matric number '{target_clean}' matched on document."

    return False, (
        f"Matric number '{target_clean}' did not match any number found on the document."
    )


def _match_full_name(doc_text: str, full_name: str) -> Tuple[bool, str]:
    """Check whether the student's legal full name appears in `doc_text`."""
    tokens = _normalize_name_tokens(full_name)
    if not tokens:
        return False, "No full legal name was provided for verification."

    doc_lower = (doc_text or "").lower()
    doc_words = set(re.findall(r"[a-z]{2,}", doc_lower))
    if not doc_words:
        return False, (
            "Could not read your name clearly on the document. "
            "Upload a clear image or PDF where your full name is visible."
        )

    matched_tokens = [t for t in tokens if (t in doc_words or t in doc_lower)]

    if len(tokens) == 1:
        ok = len(matched_tokens) == 1
    else:
        # Require at least two matching name parts (or all tokens if 2 parts)
        required = min(len(tokens), 2 if len(tokens) >= 2 else 1)
        ok = len(matched_tokens) >= required

    if ok:
        return True, f"Name '{full_name.strip()}' matched document text."

    return False, (
        f"Name '{full_name.strip()}' did not match the name on the document "
        f"(matched {len(matched_tokens)} of {len(tokens)} name parts)."
    )


def screen_verification_doc(
    image_path: str,
    full_name: str = "",
    matric_no: str = "",
    ai_threshold: float = 70.0,
) -> Dict[str, Any]:
    """Screen an uploaded ID or admission letter against name, matric, and AI checks.

    Returns a dictionary consumed by `app.py`:
      - `passed` (bool): True only when AI image check passes AND matric & name match.
      - `reason` (str): Clear human-readable explanation for admin and student when
        declined, or screening summary when passed.
      - `ai_score` (float): 0–100 score from AI-generated / tampering check.
      - `flags` (list[str]): Diagnostic flags.
      - `checks` (dict): Granular results for `ai_image`, `matric_match`, and `name_match`.
    """
    ai_score, flags = _ai_generation_score_and_flags(image_path)
    extracted_text = extract_document_text(image_path)

    ai_ok = ai_score < ai_threshold
    if not ai_ok:
        flags.append("ai_generated_or_manipulated")

    matric_ok, matric_msg = _match_matric(extracted_text, matric_no)
    name_ok, name_msg = _match_full_name(extracted_text, full_name)

    checks = {
        "ai_image": {
            "passed": ai_ok,
            "score": ai_score,
            "detail": (
                "Document passed AI-generated/tampering check."
                if ai_ok
                else f"Document flagged by AI check (score {ai_score}/100)."
            ),
        },
        "matric_match": {
            "passed": matric_ok,
            "detail": matric_msg,
        },
        "name_match": {
            "passed": name_ok,
            "detail": name_msg,
        },
    }

    reasons: List[str] = []
    if not ai_ok:
        reasons.append(
            f"Document appears AI-generated or digitally altered (AI score: {ai_score}/100)."
        )
    if not matric_ok:
        reasons.append(matric_msg)
    if not name_ok:
        reasons.append(name_msg)

    passed = bool(ai_ok and matric_ok and name_ok)

    if passed:
        reason = (
            "AI screening passed (name, matric number, and authenticity checks matched) "
            "— awaiting final admin approval."
        )
    else:
        reason = " ".join(reasons) if reasons else "Document could not be verified automatically."

    return {
        "passed": passed,
        "reason": reason,
        "ai_score": ai_score,
        "flags": flags,
        "checks": checks,
        "extracted_text_preview": (extracted_text or "")[:300],
    }
Analyzing