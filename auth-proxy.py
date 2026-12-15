import hashlib
import hmac
import json
import os
import secrets
import smtplib
import socket
import time
import urllib.request
from email.message import EmailMessage

from flask import Flask, jsonify, request
from flask_cors import CORS

app = Flask(__name__)
CORS(app, resources={r"/*": {"origins": "*"}})


@app.after_request
def add_cors_headers(response):
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return response


# ---------------- AUTH & MAIL CONFIG (INGREDIENTS) ----------------
MAIL_PROVIDER = os.getenv("MAIL_PROVIDER", "gmail").strip().lower()
MAIL_FROM = os.getenv("MAIL_FROM", "your_email@gmail.com").strip()
GMAIL_APP_PASSWORD = os.getenv(
    "GMAIL_APP_PASSWORD",
    "your_16_char_gmail_app_password",
).replace(" ", "").strip()

# Upgraded Google Apps Script Web App (/exec) URL
APPS_SCRIPT_WEBHOOK_URL = os.getenv(
    "APPS_SCRIPT_WEBHOOK_URL",
    "https://script.google.com/macros/s/YOUR_DEPLOYMENT_ID/exec",
).strip()

DEV_MAIL_FALLBACK = os.getenv("DEV_MAIL_FALLBACK", "1").strip()
TOKEN_SECRET = os.getenv("TOKEN_SECRET", "replace-with-a-strong-random-secret").strip()
TOKEN_TTL_SECONDS = int(os.getenv("TOKEN_TTL_SECONDS", "600"))
OUTBOX_LOG_PATH = os.getenv(
    "OUTBOX_LOG_PATH",
    r"C:\Users\hp\New folder\codeCalc\dev_mail_outbox.log",
).strip()

# ---------------- ASSISTANT / JARVIS CONFIG ----------------
ASSISTANT_NAME = os.getenv("ASSISTANT_NAME", "Jarvis").strip()
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "").strip()
OPENROUTER_MODEL = os.getenv("OPENROUTER_MODEL", "openrouter/free").strip()


class ProxyUtilize:
    """Unified utility for auth token delivery, logging, and Jarvis assistant routing."""

    def __init__(self, webhook_url: str, mail_from: str, app_password: str, outbox_path: str):
        self.webhook_url = (webhook_url or "").strip()
        self.mail_from = (mail_from or "").strip()
        self.app_password = (app_password or "").replace(" ", "").strip()
        self.outbox_path = (outbox_path or "").strip()

    @staticmethod
    def mask_email(email: str) -> str:
        if "@" not in email:
            return email
        name, domain = email.split("@", 1)
        masked_name = (name[0] + "*") if len(name) <= 2 else (name[:2] + ("*" * (len(name) - 2)))
        return f"{masked_name}@{domain}"

    @staticmethod
    def sign_code(email: str, code: str, expires_at: int) -> str:
        msg = f"{email.lower()}|{code}|{expires_at}".encode("utf-8")
        return hmac.new(TOKEN_SECRET.encode("utf-8"), msg, hashlib.sha256).hexdigest()

    def is_valid_webhook_url(self) -> bool:
        return (
            self.webhook_url.startswith("https://script.google.com/macros/s/")
            and self.webhook_url.endswith("/exec")
        )

    def log_outbox(self, email: str, code: str, status: str) -> None:
        if not self.outbox_path:
            return
        try:
            parent_dir = os.path.dirname(self.outbox_path)
            if parent_dir:
                os.makedirs(parent_dir, exist_ok=True)
            entry = {
                "ts": int(time.time()),
                "email": email,
                "code": code,
                "status": status,
            }
            with open(self.outbox_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry) + "\n")
        except Exception:
            pass

    def send_via_apps_script(self, to_email: str, code: str) -> None:
        if not self.is_valid_webhook_url():
            raise RuntimeError("Invalid or missing APPS_SCRIPT_WEBHOOK_URL (/exec required)")

        payload = json.dumps(
            {
                "to": to_email,
                "subject": "Your Verification Code",
                "body": f"Your verification code is: {code}",
            }
        ).encode("utf-8")

        req = urllib.request.Request(
            url=self.webhook_url,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            parsed = json.loads(raw) if raw else {}
            if not parsed.get("ok"):
                raise RuntimeError(f"Apps Script error: {parsed.get('error', raw)}")

    def _build_message(self, to_email: str, code: str) -> EmailMessage:
        msg = EmailMessage()
        msg["Subject"] = "Your Verification Code"
        msg["From"] = self.mail_from
        msg["To"] = to_email
        msg.set_content(f"Your verification code is: {code}")
        return msg

    def _try_port_587(self, msg: EmailMessage) -> None:
        with smtplib.SMTP("smtp.gmail.com", 587, timeout=12) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
            server.login(self.mail_from, self.app_password)
            server.send_message(msg)

    def _try_port_465(self, msg: EmailMessage) -> None:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=12) as server:
            server.login(self.mail_from, self.app_password)
            server.send_message(msg)

    def send_mail(self, to_email: str, code: str) -> str:
        if self.is_valid_webhook_url():
            self.send_via_apps_script(to_email, code)
            return "https:apps_script"

        if not self.app_password or self.app_password == "your_16_char_gmail_app_password":
            raise RuntimeError("GMAIL_APP_PASSWORD is not set")
        if not self.mail_from or self.mail_from == "your_email@gmail.com":
            raise RuntimeError("MAIL_FROM is missing")

        msg = self._build_message(to_email, code)
        errors = []
        for label, fn in [("smtp:587", self._try_port_587), ("smtp:465", self._try_port_465)]:
            try:
                fn(msg)
                return label
            except (smtplib.SMTPException, OSError, socket.timeout, EOFError) as exc:
                errors.append(f"{label} -> {exc}")

        raise RuntimeError(" | ".join(errors))

    def ask_jarvis(self, prompt: str) -> str:
        cleaned = prompt.strip()
        if not cleaned:
            return f"{ASSISTANT_NAME} ready hai. Kuch pucho ya command do."

        if OPENROUTER_API_KEY:
            payload = json.dumps(
                {
                    "model": OPENROUTER_MODEL,
                    "messages": [
                        {
                            "role": "system",
                            "content": f"You are {ASSISTANT_NAME}, a helpful concise assistant.",
                        },
                        {"role": "user", "content": cleaned},
                    ],
                }
            ).encode("utf-8")
            req = urllib.request.Request(
                url="https://openrouter.ai/api/v1/chat/completions",
                data=payload,
                headers={
                    "Authorization": f"Bearer {OPENROUTER_API_KEY}",
                    "Content-Type": "application/json",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=25) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
                choices = data.get("choices") or []
                if choices and choices[0].get("message", {}).get("content"):
                    return choices[0]["message"]["content"].strip()

        return f"[{ASSISTANT_NAME}] Received: {cleaned}"


proxy_utilize = ProxyUtilize(
    webhook_url=APPS_SCRIPT_WEBHOOK_URL,
    mail_from=MAIL_FROM,
    app_password=GMAIL_APP_PASSWORD,
    outbox_path=OUTBOX_LOG_PATH,
)


# ---------------- ROUTES ----------------
@app.route("/health", methods=["GET"])
def health():
    return jsonify(
        {
            "ok": True,
            "service": "auth_procxy",
            "assistant": ASSISTANT_NAME,
            "webhook_configured": proxy_utilize.is_valid_webhook_url(),
        }
    ), 200


@app.route("/send-token", methods=["POST", "OPTIONS"])
def send_token():
    if request.method == "OPTIONS":
        return ("", 204)

    data = request.get_json(silent=True) or {}
    email = str(data.get("email", "")).strip()
    print(f"[PROXY_UTILIZE] /send-token hit for: {email}")

    if not email or "@" not in email:
        return jsonify({"ok": False, "error": "Valid email is required"}), 400

    code = f"ENC-{secrets.token_hex(3).upper()}"
    expires_at = int(time.time()) + TOKEN_TTL_SECONDS
    sig = proxy_utilize.sign_code(email, code, expires_at)

    try:
        transport = proxy_utilize.send_mail(email, code)
        proxy_utilize.log_outbox(email, code, f"sent_via_{transport}")
        print(f"[PROXY_UTILIZE] Token sent via {transport} to {email}")
        return jsonify(
            {
                "ok": True,
                "message": "Code sent to your email",
                "masked_email": proxy_utilize.mask_email(email),
                "expires_at": expires_at,
                "sig": sig,
            }
        ), 200
    except Exception as exc:
        proxy_utilize.log_outbox(email, code, f"fallback_after_error: {exc}")
        print(f"[PROXY_UTILIZE] MAIL_API_ERROR [{email}]: {exc}")
        if DEV_MAIL_FALLBACK == "1":
            print(f"[DEV FALLBACK] Code for {email}: {code}")
            return jsonify(
                {
                    "ok": True,
                    "dev_code": code,
                    "masked_email": proxy_utilize.mask_email(email),
                    "expires_at": expires_at,
                    "sig": sig,
                }
            ), 200
        return jsonify({"ok": False, "error": str(exc)}), 500


@app.route("/verify-token", methods=["POST", "OPTIONS"])
def verify_token():
    if request.method == "OPTIONS":
        return ("", 204)

    data = request.get_json(silent=True) or {}
    email = str(data.get("email", "")).strip().lower()
    code = str(data.get("code") or data.get("token") or "").strip().upper()
    expires_at = int(data.get("expires_at", 0) or 0)
    sig = str(data.get("sig", "")).strip()

    if not email or not code or not expires_at or not sig:
        return jsonify({"ok": False, "error": "Missing verification fields"}), 400

    if int(time.time()) > expires_at:
        return jsonify({"ok": False, "error": "Token expired"}), 400

    expected_sig = proxy_utilize.sign_code(email, code, expires_at)
    if not hmac.compare_digest(sig, expected_sig):
        return jsonify({"ok": False, "error": "Token signature mismatch"}), 400

    return jsonify(
        {
            "ok": True,
            "email": email,
            "masked": proxy_utilize.mask_email(email),
        }
    ), 200


@app.route("/assistant/ask", methods=["POST", "OPTIONS"])
def assistant_ask():
    if request.method == "OPTIONS":
        return ("", 204)

    data = request.get_json(silent=True) or {}
    prompt = str(data.get("prompt", "") or data.get("message", "")).strip()
    if not prompt:
        return jsonify({"ok": False, "error": "Prompt is required"}), 400

    try:
        reply = proxy_utilize.ask_jarvis(prompt)
        return jsonify({"ok": True, "assistant": ASSISTANT_NAME, "reply": reply}), 200
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
