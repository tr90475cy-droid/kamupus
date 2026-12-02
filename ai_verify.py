import os, json
from google import genai
from google.genai import types
from pydantic import BaseModel
from typing import Optional

GEMINI_API_KEY = os.environ.get('GEMINI_API_KEY', '')
MODEL = os.environ.get('AI_VERIFY_MODEL', 'gemini-2.5-flash')

class VerificationScreen(BaseModel):
    document_type: str  # "admission_letter", "id_card", "other", "unreadable"
    full_name: Optional[str]
    matric_no: Optional[str]
    institution: Optional[str]
    admission_year: Optional[str]
    looks_tampered: bool
    tamper_reasons: list[str]
    confidence: int  # 0-100, how confident the model is in its reading

def screen_admission_letter(image_bytes: bytes, mime_type: str, submitted: dict) -> dict:
    """
    L1 screening: extract fields + flag tampering + compare to submitted form.
    NEVER returns an auto-approve decision. Human must approve.
    """
    if not GEMINI_API_KEY:
        return {'ok': False, 'error': 'GEMINI_API_KEY not set', 'screening': None}

    client = genai.Client(api_key=GEMINI_API_KEY)

    prompt = f"""You are screening a student admission letter for a campus app.
Extract the fields below exactly as written. Then assess whether the document
looks tampered with (inconsistent fonts, misaligned text, paste artifacts,
mismatched seals, etc.). Be strict: if unsure, set looks_tampered=True and
explain why. Do NOT approve or reject — only screen and report.

Submitted by the user (cross-check these):
  Full name: {submitted.get('full_name')}
  Matric number: {submitted.get('matric_no')}
  Institution: {submitted.get('institution')}
  Admission year: {submitted.get('admission_year')}
"""

    try:
        resp = client.models.generate_content(
            model=MODEL,
            contents=[
                types.Part.from_text(prompt),
                types.Part.from_bytes(data=image_bytes, mime_type=mime_type),
            ],
            config=types.GenerateContentConfig(
                response_mime_type='application/json',
                response_schema=VerificationScreen,
            ),
        )
        parsed = VerificationScreen.model_validate_json(resp.text)

        # Cross-check submitted vs extracted
        mismatches = []
        if parsed.full_name and submitted.get('full_name'):
            if parsed.full_name.strip().lower() != submitted['full_name'].strip().lower():
                mismatches.append('name_mismatch')
        if parsed.matric_no and submitted.get('matric_no'):
            if parsed.matric_no.strip().upper() != submitted['matric_no'].strip().upper():
                mismatches.append('matric_mismatch')

        return {
            'ok': True,
            'screening': {
                'extracted': parsed.model_dump(),
                'mismatches': mismatches,
                'auto_approve': False,  # L1: ALWAYS false
            },
        }
    except Exception as e:
        return {'ok': False, 'error': str(e), 'screening': None}