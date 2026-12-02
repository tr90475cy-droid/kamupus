"""
Kamupus Verification Service (Python / FastAPI) — SOFT LOCK version
- Signup is instant (name + matric + email + password)
- Email verification -> tier "locked" (browse only)
- Document verification -> "verified" (full access) or "pending" (manual review)
- All action endpoints (post/comment/chat/like) use require_verified guard
"""

import re
import sqlite3
import smtplib
import secrets
from datetime import datetime, timedelta
from email.mime.text import MIMEText
from typing import Optional

from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Depends
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel, EmailStr
from passlib.context import CryptContext
import pytesseract
from PIL import Image
from rapidfuzz import fuzz
import io

# ----------------------------------------------------------------------------
# CONFIG
# ----------------------------------------------------------------------------
ADMIN_EMAIL = "admin@kamupus.com"
SMTP_HOST = "smtp.gmail.com"
SMTP_PORT = 587
SMTP_USER = "your_email@gmail.com"
SMTP_PASS = "your_app_password"
BASE_URL = "http://localhost:8000"
DB_PATH = "kamupus.db"
NAME_MATCH_THRESHOLD = 70

# pytesseract.pytesseract.tesseract_cmd = r"C:\Program Files\Tesseract-OCR\tesseract.exe"

app = FastAPI(title="Kamupus Verification Service")
pwd = CryptContext(schemes=["bcrypt"], deprecated="auto")
bearer = HTTPBearer(auto_error=False)

# ----------------------------------------------------------------------------
# DATABASE
# ----------------------------------------------------------------------------
def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with db() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            matric TEXT NOT NULL UNIQUE,
            email TEXT NOT NULL UNIQUE,
            phone TEXT,
            password_hash TEXT NOT NULL,
            email_verified INTEGER DEFAULT 0,
            verify_token TEXT,
            token_expires TEXT,
            tier TEXT DEFAULT 'unverified',   -- unverified | locked | pending | verified
            faculty TEXT,
            department TEXT,
            level TEXT,
            admission_year TEXT,
            document_type TEXT,
            verification_status TEXT,
            verification_reason TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS verification_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            status TEXT,
            reason TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        """)

init_db()

# ----------------------------------------------------------------------------
# HELPERS
# ----------------------------------------------------------------------------
def normalize_matric(s: str) -> str:
    return re.sub(r"[\s/\-_.]", "", s or "").lower()

def send_email(to: str, subject: str, body: str):
    if SMTP_USER == "your_email@gmail.com":
        print(f"\n[EMAIL SKIPPED — no SMTP config]\nTo: {to}\nSubject: {subject}\n{body}\n")
        return
    msg = MIMEText(body)
    msg["Subject"] = subject
    msg["From"] = SMTP_USER
    msg["To"] = to
    with smtplib.SMTP(SMTP_HOST, SMTP_PORT) as server:
        server.starttls()
        server.login(SMTP_USER, SMTP_PASS)
        server.send_message(msg)

def current_user(creds: HTTPAuthorizationCredentials = Depends(bearer)):
    if not creds:
        raise HTTPException(401, "Not logged in")
    with db() as conn:
        row = conn.execute("SELECT * FROM users WHERE id=?", (int(creds.credentials),)).fetchone()
    if not row:
        raise HTTPException(401, "Invalid token")
    return row

def require_verified(user=Depends(current_user)):
    """
    THE SOFT-LOCK GUARD.
    Attach this to every action endpoint (post, comment, chat, like, DM).
    Locked / pending / unverified users get a clear 403.
    """
    if user["tier"] != "verified":
        raise HTTPException(
            403,
            "Verify your student ID or admission letter to unlock this action."
        )
    return user

# ----------------------------------------------------------------------------
# SCHEMAS
# ----------------------------------------------------------------------------
class RegisterIn(BaseModel):
    name: str
    matric: str
    email: EmailStr
    password: str
    phone: Optional[str] = None

class LoginIn(BaseModel):
    email: EmailStr
    password: str

class ProfileIn(BaseModel):
    faculty: Optional[str] = None
    department: Optional[str] = None
    level: Optional[str] = None
    admission_year: Optional[str] = None

# ----------------------------------------------------------------------------
# 1. REGISTER — instant, no document needed
# ----------------------------------------------------------------------------
@app.post("/register")
def register(data: RegisterIn):
    name = data.name.strip()
    matric = data.matric.strip()

    if len(matric) < 4 or len(matric) > 20:
        raise HTTPException(400, "Matric number looks invalid (must be 4–20 characters)")
    if not re.fullmatch(r"[A-Za-z0-9/\-_.]+", matric):
        raise HTTPException(400, "Matric number contains invalid characters")

    token = secrets.token_urlsafe(32)
    expires = (datetime.utcnow() + timedelta(hours=24)).isoformat()

    with db() as conn:
        if conn.execute("SELECT 1 FROM users WHERE matric=?", (matric,)).fetchone():
            raise HTTPException(409, "This matric number is already registered")
        if conn.execute("SELECT 1 FROM users WHERE email=?", (data.email,)).fetchone():
            raise HTTPException(409, "This email is already registered")

        conn.execute(
            """INSERT INTO users (name, matric, email, phone, password_hash, verify_token, token_expires, tier)
               VALUES (?, ?, ?, ?, ?, ?, ?, 'unverified')""",
            (name, matric, data.email, data.phone, pwd.hash(data.password), token, expires),
        )

    link = f"{BASE_URL}/verify-email?token={token}"
    send_email(
        data.email,
        "Verify your Kamupus email",
        f"Hi {name},\n\nWelcome to Kamupus! Click to verify your email:\n{link}\n\nLink expires in 24 hours.",
    )
    return {"message": "Registered. Check your email to verify your account."}

# ----------------------------------------------------------------------------
# 2. VERIFY EMAIL -> tier becomes "locked" (browse only)
# ----------------------------------------------------------------------------
@app.get("/verify-email")
def verify_email(token: str):
    with db() as conn:
        row = conn.execute("SELECT * FROM users WHERE verify_token=?", (token,)).fetchone()
        if not row:
            raise HTTPException(400, "Invalid or already-used token")
        if datetime.fromisoformat(row["token_expires"]) < datetime.utcnow():
            raise HTTPException(400, "Token expired — register again or request a new link")

        conn.execute(
            "UPDATE users SET email_verified=1, tier='locked', verify_token=NULL WHERE id=?",
            (row["id"],),
        )
    return {"message": "Email verified! You can browse Kamupus — verify a document to unlock posting."}

# ----------------------------------------------------------------------------
# 3. LOGIN
# ----------------------------------------------------------------------------
@app.post("/login")
def login(data: LoginIn):
    with db() as conn:
        row = conn.execute("SELECT * FROM users WHERE email=?", (data.email,)).fetchone()
    if not row or not pwd.verify(data.password, row["password_hash"]):
        raise HTTPException(401, "Wrong email or password")
    if not row["email_verified"]:
        raise HTTPException(403, "Please verify your email first")
    return {
        "token": str(row["id"]),
        "tier": row["tier"],
        "can_interact": row["tier"] == "verified",
    }

# ----------------------------------------------------------------------------
# 4. PROFILE UPDATE — faculty / department / level / admission_year
# ----------------------------------------------------------------------------
@app.post("/profile/update")
def update_profile(data: ProfileIn, user=Depends(current_user)):
    with db() as conn:
        conn.execute(
            """UPDATE users
               SET faculty = COALESCE(?, faculty),
                   department = COALESCE(?, department),
                   level = COALESCE(?, level),
                   admission_year = COALESCE(?, admission_year)
               WHERE id = ?""",
            (data.faculty, data.department, data.level, data.admission_year, user["id"]),
        )
        row = conn.execute("SELECT * FROM users WHERE id=?", (user["id"],)).fetchone()

    return {
        "message": "Profile updated.",
        "faculty": row["faculty"],
        "department": row["department"],
        "level": row["level"],
        "admission_year": row["admission_year"],
    }

# ----------------------------------------------------------------------------
# 5. VERIFY DOCUMENT (the AI bot)
# ----------------------------------------------------------------------------
@app.post("/verify-document")
async def verify_document(
    document_type: str = Form(...),                 # "id_card" or "admission_letter"
    file: UploadFile = File(...),
    user=Depends(current_user),
):
    if document_type not in ("id_card", "admission_letter"):
        raise HTTPException(400, "document_type must be id_card or admission_letter")
    if user["tier"] == "verified":
        raise HTTPException(400, "Already verified")
    if user["tier"] == "pending":
        raise HTTPException(400, "Your document is already under review")

    try:
        image_bytes = await file.read()
        img = Image.open(io.BytesIO(image_bytes))
        ocr_text = pytesseract.image_to_string(img)
    except Exception as e:
        return _record(user, "REJECTED", f"Image could not be read: {e}")

    flat_text = normalize_matric(ocr_text)
    user_matric = normalize_matric(user["matric"])

    if len(flat_text) < 15:
        return _record(user, "REJECTED", "Document is too blurry or unreadable. Please re-upload a clearer photo.")

    matric_found = user_matric in flat_text
    name_score = fuzz.token_set_ratio(user["name"].lower(), ocr_text.lower())
    name_found = name_score >= NAME_MATCH_THRESHOLD

    keywords = ["admission", "offer", "university", "polytechnic", "college",
                "matriculation", "student", "faculty", "department", "provost", "registrar"]
    keyword_hit = any(k in ocr_text.lower() for k in keywords)

    if matric_found and name_found:
        return _record(user, "APPROVED", f"Matric found + name matched ({name_score}%). Auto-approved.")

    if document_type == "admission_letter" and (matric_found or name_found) and keyword_hit:
        return _record(user, "APPROVED", f"Admission letter looks valid ({name_score}%). Auto-approved.")

    if matric_found or name_found:
        return _record(user, "MANUAL_REVIEW", f"Partial match (matric={matric_found}, name={name_score}%). Sent to admin.")

    return _record(user, "MANUAL_REVIEW", f"No clear match (matric={matric_found}, name={name_score}%). Sent to admin.")

def _record(user, status, reason):
    # Tier transitions:
    #   APPROVED       -> verified
    #   MANUAL_REVIEW  -> pending
    #   REJECTED       -> stay locked (so they can retry)
    if status == "APPROVED":
        tier = "verified"
    elif status == "MANUAL_REVIEW":
        tier = "pending"
    else:
        tier = "locked"

    with db() as conn:
        conn.execute(
            "UPDATE users SET document_type=?, verification_status=?, verification_reason=?, tier=? WHERE id=?",
            (user["document_type"], status, reason, tier, user["id"]),
        )
        conn.execute(
            "INSERT INTO verification_logs (user_id, status, reason) VALUES (?, ?, ?)",
            (user["id"], status, reason),
        )

    if status == "APPROVED":
        send_email(user["email"], "You're verified on Kamupus!",
                   f"Hi {user['name']},\n\nYour document was approved. You now have full access — post, comment and chat!\n\n— Kamupus")
        send_email(ADMIN_EMAIL, "New verified user",
                   f"{user['name']} ({user['matric']}) was auto-approved.\nReason: {reason}")
    elif status == "MANUAL_REVIEW":
        send_email(ADMIN_EMAIL, "Verification needs review",
                   f"{user['name']} ({user['matric']}) needs manual review.\nReason: {reason}")
    else:
        send_email(user["email"], "Please re-upload your document",
                   f"Hi {user['name']},\n\nWe couldn't read your document: {reason}\nPlease try again with a clearer photo.\n\n— Kamupus")

    return {"status": status, "reason": reason, "tier": tier, "can_interact": tier == "verified"}

# ----------------------------------------------------------------------------
# 6. ME — frontend uses can_interact to enable/grey-out action buttons
# ----------------------------------------------------------------------------
@app.get("/me")
def me(user=Depends(current_user)):
    return {
        "name": user["name"],
        "matric": user["matric"],
        "email": user["email"],
        "phone": user["phone"],
        "tier": user["tier"],
        "can_interact": user["tier"] == "verified",
        "faculty": user["faculty"],
        "department": user["department"],
        "level": user["level"],
        "admission_year": user["admission_year"],
        "verification_status": user["verification_status"],
        "verification_reason": user["verification_reason"],
    }

# ----------------------------------------------------------------------------
# 7. EXAMPLE ACTION ENDPOINTS — show how require_verified is used
#    (replace these with your real post/comment/chat handlers)
# ----------------------------------------------------------------------------
@app.post("/posts")
def create_post(content: str = Form(...), user=Depends(require_verified)):
    return {"message": "Post created", "author": user["name"], "content": content}

@app.post("/comments")
def create_comment(post_id: int = Form(...), content: str = Form(...), user=Depends(require_verified)):
    return {"message": "Comment created", "post_id": post_id, "author": user["name"]}

@app.post("/messages")
def send_message(to_user: int = Form(...), content: str = Form(...), user=Depends(require_verified)):
    return {"message": "Message sent", "to": to_user, "from": user["name"]}