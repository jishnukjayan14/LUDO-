"""
Authentication & Session helpers for Ludo India:
- .env loader (no external dependencies)
- HMAC-SHA256 signed session tokens
- Real Google ID Token verification via Google OAuth2 tokeninfo
- Real 6-digit Email OTP delivery via Resend API or SMTP (with local dev console fallback)
"""
import os
import re
import json
import time
import hmac
import base64
import hashlib
import smtplib
import asyncio
import urllib.parse
from email.message import EmailMessage
from typing import Dict, Any, Optional, Tuple
import tornado.httpclient

EMAIL_REGEX = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")


def load_env_file(env_path: Optional[str] = None):
    path = env_path or os.path.join(os.path.dirname(__file__), ".env")
    if not os.path.exists(path):
        return
    try:
        with open(path, "r", encoding="utf-8") as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key = key.strip()
                val = val.strip().strip('"').strip("'")
                if key:
                    os.environ.setdefault(key, val)
    except Exception:
        pass


def is_valid_email(email: str) -> bool:
    return bool(email and EMAIL_REGEX.match(email.strip()))


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(val: str) -> bytes:
    pad = "=" * ((4 - len(val) % 4) % 4)
    return base64.urlsafe_b64decode(val + pad)


def issue_session_token(
    account_id: str,
    auth_provider: str,
    email: str,
    secret: str,
    ttl_seconds: int = 30 * 86400,
) -> str:
    now = int(time.time())
    payload = {
        "sub": account_id,
        "provider": auth_provider,
        "email": (email or "").lower(),
        "iat": now,
        "exp": now + ttl_seconds,
    }
    payload_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    sig = hmac.new(secret.encode("utf-8"), payload_b64.encode("ascii"), hashlib.sha256).digest()
    return f"{payload_b64}.{_b64url_encode(sig)}"


def verify_session_token(token: str, secret: str) -> Optional[Dict[str, Any]]:
    if not token or "." not in token or not secret:
        return None
    try:
        payload_b64, sig_b64 = token.split(".", 1)
        expected_sig = hmac.new(secret.encode("utf-8"), payload_b64.encode("ascii"), hashlib.sha256).digest()
        provided_sig = _b64url_decode(sig_b64)
        if not hmac.compare_digest(expected_sig, provided_sig):
            return None
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        if int(payload.get("exp", 0)) <= int(time.time()):
            return None
        if not payload.get("sub"):
            return None
        return payload
    except Exception:
        return None


def get_auth_config() -> Dict[str, Any]:
    google_client_id = os.environ.get("GOOGLE_CLIENT_ID", "").strip()
    brevo_key = os.environ.get("BREVO_API_KEY", "").strip()
    resend_key = os.environ.get("RESEND_API_KEY", "").strip()
    smtp_user = os.environ.get("SMTP_USER", "").strip()
    smtp_pass = os.environ.get("SMTP_PASS", "").strip()
    is_prod = os.environ.get("LUDO_ENV", "development").strip().lower() == "production"
    return {
        "googleEnabled": bool(google_client_id),
        "googleClientId": google_client_id,
        "emailOtpEnabled": True,
        "emailDeliveryConfigured": bool(brevo_key or resend_key or (smtp_user and smtp_pass)),
        "isProduction": is_prod,
    }


async def verify_google_id_token(id_token: str, expected_client_id: str) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
    if not id_token or len(id_token) < 20:
        return False, "Missing or invalid Google token.", None
    if not expected_client_id:
        return False, "Google Sign-In is not configured on the server (missing GOOGLE_CLIENT_ID).", None

    url = f"https://oauth2.googleapis.com/tokeninfo?id_token={urllib.parse.quote(id_token)}"
    client = tornado.httpclient.AsyncHTTPClient()
    try:
        resp = await client.fetch(url, request_timeout=10.0, raise_error=False)
    except Exception:
        return False, "Could not verify Google token right now. Please try again.", None

    if resp.code != 200:
        return False, "Google token verification failed.", None

    try:
        payload = json.loads(resp.body.decode("utf-8"))
    except Exception:
        return False, "Invalid Google verification response.", None

    if payload.get("aud") != expected_client_id:
        return False, "Google token client mismatch.", None

    email_verified = str(payload.get("email_verified", "")).lower() == "true"
    email = (payload.get("email") or "").strip().lower()
    sub = (payload.get("sub") or "").strip()
    if not email_verified or not email or not sub:
        return False, "Google account must have a verified email address.", None

    exp = int(payload.get("exp") or 0)
    if exp <= int(time.time()):
        return False, "Google login session expired. Please try again.", None

    name = (payload.get("name") or email.split("@")[0]).strip()
    return True, "Verified", {
        "sub": sub,
        "email": email,
        "name": name,
        "picture": payload.get("picture", ""),
    }


def _send_smtp_sync(host: str, port: int, user: str, password: str, sender: str, to_email: str, otp_code: str):
    msg = EmailMessage()
    msg["Subject"] = f"Ludo India Login OTP: {otp_code}"
    msg["From"] = sender
    msg["To"] = to_email
    msg.set_content(
        f"Your Ludo India verification code is: {otp_code}\n\n"
        "This code expires in 10 minutes. Do not share it with anyone."
    )
    msg.add_alternative(
        f"""
        <div style="font-family:sans-serif;max-width:420px;margin:auto;padding:24px;background:#0f172a;color:#f8fafc;border-radius:16px;">
            <h2 style="color:#fbbf24;margin-top:0;">🎲 Ludo India</h2>
            <p>Use the verification code below to sign in:</p>
            <div style="font-size:32px;font-weight:800;letter-spacing:8px;text-align:center;padding:16px;background:#1e293b;border-radius:12px;color:#34d399;">
                {otp_code}
            </div>
            <p style="font-size:12px;color:#94a3b8;margin-top:16px;">Valid for 10 minutes. If you didn't request this, ignore this email.</p>
        </div>
        """,
        subtype="html",
    )

    if port == 465:
        with smtplib.SMTP_SSL(host, port, timeout=15) as server:
            server.login(user, password)
            server.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=15) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
            server.login(user, password)
            server.send_message(msg)


async def deliver_email_otp(email: str, otp_code: str) -> Tuple[bool, str, str]:
    otp_html = (
        "<div style=\"font-family:sans-serif;max-width:420px;margin:auto;padding:24px;background:#0f172a;color:#f8fafc;border-radius:16px;\">"
        "<h2 style=\"color:#fbbf24;margin-top:0;\">🎲 Ludo India</h2>"
        "<p>Use the verification code below to sign in:</p>"
        f"<div style=\"font-size:32px;font-weight:800;letter-spacing:8px;text-align:center;padding:16px;background:#1e293b;border-radius:12px;color:#34d399;\">{otp_code}</div>"
        "<p style=\"font-size:12px;color:#94a3b8;margin-top:16px;\">Valid for 10 minutes. Do not share this code with anyone.</p>"
        "</div>"
    )

    brevo_key = os.environ.get("BREVO_API_KEY", "").strip()
    brevo_sender_email = (os.environ.get("BREVO_SENDER_EMAIL") or os.environ.get("SMTP_USER") or "").strip()
    brevo_sender_name = os.environ.get("BREVO_SENDER_NAME", "Ludo India").strip()
    if brevo_key and brevo_sender_email:
        client = tornado.httpclient.AsyncHTTPClient()
        body = json.dumps({
            "sender": {"name": brevo_sender_name, "email": brevo_sender_email},
            "to": [{"email": email}],
            "subject": f"Ludo India Login OTP: {otp_code}",
            "htmlContent": otp_html,
        })
        try:
            resp = await client.fetch(
                "https://api.brevo.com/v3/smtp/email",
                method="POST",
                headers={
                    "api-key": brevo_key,
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
                body=body,
                request_timeout=10.0,
                raise_error=False,
            )
            if 200 <= resp.code < 300:
                return True, "brevo", f"6-digit OTP sent to {email}. Check your inbox!"
            print(f"[Ludo India AUTH] Brevo error {resp.code}: {resp.body}")
            return False, "brevo", "Failed to send OTP email via Brevo."
        except Exception as exc:
            print(f"[Ludo India AUTH] Brevo exception: {exc}")
            return False, "brevo", "Could not reach email service. Please try again."

    resend_key = os.environ.get("RESEND_API_KEY", "").strip()
    resend_from = os.environ.get("RESEND_FROM", "Ludo India <onboarding@resend.dev>").strip()
    if resend_key:
        client = tornado.httpclient.AsyncHTTPClient()
        body = json.dumps({
            "from": resend_from,
            "to": [email],
            "subject": f"Ludo India Login OTP: {otp_code}",
            "html": otp_html,
        })
        try:
            resp = await client.fetch(
                "https://api.resend.com/emails",
                method="POST",
                headers={
                    "Authorization": f"Bearer {resend_key}",
                    "Content-Type": "application/json",
                },
                body=body,
                request_timeout=10.0,
                raise_error=False,
            )
            if 200 <= resp.code < 300:
                return True, "resend", f"6-digit OTP sent to {email}. Check your inbox!"
            print(f"[Ludo India AUTH] Resend error {resp.code}: {resp.body}")
            return False, "resend", "Failed to send OTP email via Resend."
        except Exception as exc:
            print(f"[Ludo India AUTH] Resend exception: {exc}")
            return False, "resend", "Could not reach email service. Please try again."

    smtp_user = os.environ.get("SMTP_USER", "").strip()
    smtp_pass = os.environ.get("SMTP_PASS", "").strip()
    smtp_host = os.environ.get("SMTP_HOST", "smtp.gmail.com").strip()
    smtp_port = int(os.environ.get("SMTP_PORT", "587") or "587")
    smtp_from = os.environ.get("SMTP_FROM", smtp_user).strip()

    if smtp_user and smtp_pass:
        try:
            await asyncio.to_thread(
                _send_smtp_sync, smtp_host, smtp_port, smtp_user, smtp_pass, smtp_from, email, otp_code
            )
            return True, "smtp", f"6-digit OTP sent to {email}. Check your inbox!"
        except Exception as exc:
            print(f"[Ludo India AUTH] SMTP send error: {exc}")
            return False, "smtp", "Failed to send OTP email. Verify SMTP credentials in .env."

    is_prod = os.environ.get("LUDO_ENV", "development").strip().lower() == "production"
    if not is_prod:
        print("\n==================================================")
        print(f"  [DEV EMAIL OTP] Email: {email}")
        print(f"  [DEV EMAIL OTP] Code : {otp_code}  (valid 10m)")
        print("==================================================\n")
        return (
            True,
            "dev_console",
            f"OTP created for {email}! Check your Server Terminal console (configure SMTP/Resend in .env to send to real inboxes).",
        )

    return False, "unconfigured", "Email OTP delivery is not configured on this server."
