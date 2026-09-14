"""Standalone Resend inbound-email webhook receiver.

This service deliberately has no dependency on the Mailmerge application.  It
can receive mail for any Resend account/application configured with its API key.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

import httpx
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse

DATA_DIR = Path(os.getenv("RESEND_INBOUND_DATA_DIR", "/data"))
DB_PATH = DATA_DIR / "inbound.sqlite3"
WEBHOOK_SECRET = os.getenv("RESEND_WEBHOOK_SECRET", "")
RESEND_API_KEY = os.getenv("RESEND_API_KEY", "")
MONITOR_API_TOKEN = os.getenv("RESEND_MONITOR_API_TOKEN", "")
RESEND_API_URL = os.getenv("RESEND_API_URL", "https://api.resend.com")
MAX_WEBHOOK_BYTES = 1_000_000
MAX_SIGNATURE_AGE_SECONDS = 300


@contextmanager
def database() -> Iterator[sqlite3.Connection]:
    DATA_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("""CREATE TABLE IF NOT EXISTS webhook_events (
        event_id TEXT PRIMARY KEY,
        event_type TEXT NOT NULL,
        received_at INTEGER NOT NULL,
        payload_json TEXT NOT NULL
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS inbound_emails (
        email_id TEXT PRIMARY KEY,
        event_id TEXT NOT NULL UNIQUE REFERENCES webhook_events(event_id),
        received_at INTEGER NOT NULL,
        sender TEXT,
        recipients_json TEXT,
        subject TEXT,
        text_body TEXT,
        html_body TEXT,
        headers_json TEXT,
        attachments_json TEXT,
        message_json TEXT NOT NULL
    )""")
    try:
        yield db
        db.commit()
    finally:
        db.close()


def _decode_secret(secret: str) -> bytes:
    """Decode a Resend/Svix whsec_ secret without logging it."""
    value = secret.removeprefix("whsec_")
    try:
        return base64.b64decode(
            value + "=" * (-len(value) % 4), altchars=b"-_", validate=True
        )
    except ValueError as exc:
        raise HTTPException(500, "invalid webhook secret configuration") from exc


def verify_signature(*, body: bytes, message_id: str | None, timestamp: str | None,
                     signature: str | None) -> None:
    if not WEBHOOK_SECRET:
        raise HTTPException(503, "webhook receiver is not configured")
    if not message_id or not timestamp or not signature:
        raise HTTPException(401, "missing webhook signature")
    try:
        signed_at = int(timestamp)
    except ValueError as exc:
        raise HTTPException(401, "invalid webhook timestamp") from exc
    if abs(time.time() - signed_at) > MAX_SIGNATURE_AGE_SECONDS:
        raise HTTPException(401, "expired webhook signature")
    expected = base64.b64encode(
        hmac.new(_decode_secret(WEBHOOK_SECRET), message_id.encode() + b"." +
                 timestamp.encode() + b"." + body, hashlib.sha256).digest()
    ).decode()
    valid = any(
        value.strip().startswith("v1,") and
        hmac.compare_digest(value.strip().split(",", 1)[1], expected)
        for value in signature.split()
    )
    if not valid:
        raise HTTPException(401, "invalid webhook signature")


def event_email_id(payload: dict[str, Any]) -> str | None:
    data = payload.get("data")
    if not isinstance(data, dict):
        return None
    # Resend currently supplies email_id for email.received.  Keep id as a
    # compatibility fallback for older event payloads.
    value = data.get("email_id") or data.get("id")
    return value if isinstance(value, str) and value else None


async def fetch_email(email_id: str) -> dict[str, Any]:
    if not RESEND_API_KEY:
        raise HTTPException(503, "Resend API key is not configured")
    url = f"{RESEND_API_URL.rstrip('/')}/emails/receiving/{email_id}"
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            response = await client.get(url, headers={"Authorization": f"Bearer {RESEND_API_KEY}"})
        response.raise_for_status()
        result = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        # A non-2xx response must be retried by Resend; do not acknowledge it.
        raise HTTPException(502, "could not retrieve inbound email from Resend") from exc
    return result.get("data", result) if isinstance(result, dict) else {"data": result}


def require_monitor_token(authorization: str | None) -> None:
    if not MONITOR_API_TOKEN or not hmac.compare_digest(authorization or "", f"Bearer {MONITOR_API_TOKEN}"):
        raise HTTPException(401, "unauthorized")


app = FastAPI(title="Resend Inbound Monitor", docs_url=None, redoc_url=None)


def inbox_page() -> str:
    """A deliberately small UI; email content is always inserted as text."""
    return """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Resend Inbox Monitor</title><style>
:root{color-scheme:dark;--bg:#111522;--panel:#181e2c;--line:#2b3346;--text:#f1f5f9;--muted:#9aa6b8;--accent:#00d6ad}*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:14px/1.5 Inter,system-ui,sans-serif}.bar{display:flex;gap:10px;align-items:center;padding:14px 18px;border-bottom:1px solid var(--line);position:sticky;top:0;background:#111522}h1{font-size:17px;margin:0 auto 0 0}input,button{font:inherit;border-radius:7px;padding:8px 10px}input{width:min(360px,45vw);color:var(--text);background:var(--panel);border:1px solid var(--line)}button{border:0;background:var(--accent);color:#082019;font-weight:700;cursor:pointer}.layout{display:grid;grid-template-columns:minmax(280px,38%) 1fr;min-height:calc(100vh - 60px)}.list{border-right:1px solid var(--line);overflow:auto}.item{width:100%;background:none;color:var(--text);border:0;border-bottom:1px solid var(--line);border-radius:0;padding:13px 16px;text-align:left;font-weight:400}.item:hover,.item.active{background:#20283a}.from,.date{color:var(--muted);font-size:12px}.subject{font-weight:700;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.message{padding:24px;overflow:auto}.message h2{margin-top:0}.meta{color:var(--muted);margin-bottom:20px}.body{white-space:pre-wrap;word-break:break-word;background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:16px;min-height:12em}.empty{padding:24px;color:var(--muted)}@media(max-width:700px){.bar{flex-wrap:wrap}.bar input{width:100%}.layout{grid-template-columns:1fr}.list{border-right:0;border-bottom:1px solid var(--line);max-height:42vh}.message{min-height:48vh}}
</style></head><body><header class="bar"><h1>Resend Inbox Monitor</h1><input id="token" type="password" autocomplete="off" placeholder="Monitor access token" aria-label="Monitor access token"><button id="load">Load inbox</button><button id="clear" hidden>Forget token</button></header><main class="layout"><section id="list" class="list"><p class="empty">Enter the monitor token to load stored mail.</p></section><article id="message" class="message"><p class="empty">Select an email to view it.</p></article></main><script>
const token=document.querySelector('#token'),list=document.querySelector('#list'),message=document.querySelector('#message'),load=document.querySelector('#load'),clear=document.querySelector('#clear');
const api=path=>fetch('/inbox/api/'+path,{headers:{Authorization:'Bearer '+token.value}});
const date=value=>value?new Date(value*1000).toLocaleString():'Unknown date';
function text(el,value){el.textContent=value??'';return el} function showError(value){list.replaceChildren(text(document.createElement('p'),value));list.firstChild.className='empty'}
async function openEmail(id,button){document.querySelectorAll('.item').forEach(x=>x.classList.remove('active'));button.classList.add('active');message.replaceChildren(text(document.createElement('p'),'Loading…'));message.firstChild.className='empty';const response=await api('emails/'+encodeURIComponent(id));if(!response.ok){message.replaceChildren(text(document.createElement('p'),'Could not load this email.'));return}const email=await response.json(),title=text(document.createElement('h2'),email.subject||'(no subject)'),meta=text(document.createElement('div'),`${email.sender||'Unknown sender'} · ${date(email.received_at)}\nTo: ${JSON.parse(email.recipients_json||'[]').join(', ')}`),body=text(document.createElement('div'),email.text_body||'No plain-text body was supplied.');meta.className='meta';body.className='body';message.replaceChildren(title,meta,body)}
async function loadInbox(){const value=token.value.trim();if(!value){showError('Enter the monitor token first.');return}const response=await api('emails');if(response.status===401){showError('The monitor token was rejected.');return}if(!response.ok){showError('Inbox could not be loaded.');return}sessionStorage.setItem('resend-monitor-token',value);clear.hidden=false;const data=await response.json();list.replaceChildren();if(!data.emails.length){showError('No stored emails yet.');return}data.emails.forEach(email=>{const button=document.createElement('button'),from=text(document.createElement('div'),email.sender||'Unknown sender'),subject=text(document.createElement('div'),email.subject||'(no subject)'),when=text(document.createElement('div'),date(email.received_at));button.className='item';from.className='from';subject.className='subject';when.className='date';button.append(from,subject,when);button.onclick=()=>openEmail(email.email_id,button);list.append(button)})}
token.value=sessionStorage.getItem('resend-monitor-token')||'';clear.hidden=!token.value;load.onclick=loadInbox;clear.onclick=()=>{sessionStorage.removeItem('resend-monitor-token');token.value='';clear.hidden=true;list.replaceChildren(text(document.createElement('p'),'Token forgotten.'));list.firstChild.className='empty';message.replaceChildren(text(document.createElement('p'),'Select an email to view it.'));message.firstChild.className='empty'};if(token.value)loadInbox();
</script></body></html>"""


@app.get("/", include_in_schema=False)
def inbox() -> HTMLResponse:
    return HTMLResponse(inbox_page(), headers={
        "Cache-Control": "no-store",
        "Content-Security-Policy": "default-src 'self'; connect-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'",
        "X-Content-Type-Options": "nosniff",
    })


@app.get("/healthz")
def healthz() -> dict[str, bool]:
    return {"ok": bool(WEBHOOK_SECRET and RESEND_API_KEY and MONITOR_API_TOKEN)}


@app.post("/webhooks/resend", status_code=202)
async def resend_webhook(request: Request) -> dict[str, str]:
    raw = await request.body()
    if len(raw) > MAX_WEBHOOK_BYTES:
        raise HTTPException(413, "webhook payload too large")
    verify_signature(
        body=raw,
        message_id=request.headers.get("svix-id"),
        timestamp=request.headers.get("svix-timestamp"),
        signature=request.headers.get("svix-signature"),
    )
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise HTTPException(400, "invalid JSON payload") from exc
    if not isinstance(payload, dict):
        raise HTTPException(400, "invalid JSON payload")

    event_id = request.headers["svix-id"]
    event_type = payload.get("type")
    if not isinstance(event_type, str):
        raise HTTPException(400, "event type is required")
    with database() as db:
        exists = db.execute("SELECT 1 FROM webhook_events WHERE event_id = ?", (event_id,)).fetchone()
    if exists:
        return {"status": "duplicate"}

    email_id = event_email_id(payload) if event_type == "email.received" else None
    message = await fetch_email(email_id) if email_id else None
    now = int(time.time())
    with database() as db:
        # A concurrent retry may have won the race after the first check.
        db.execute("INSERT OR IGNORE INTO webhook_events VALUES (?, ?, ?, ?)",
                   (event_id, event_type, now, json.dumps(payload, separators=(",", ":"))))
        if email_id and message is not None:
            db.execute("""INSERT OR IGNORE INTO inbound_emails
                (email_id, event_id, received_at, sender, recipients_json, subject, text_body,
                 html_body, headers_json, attachments_json, message_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", (
                    email_id, event_id, now, message.get("from"),
                    json.dumps(message.get("to")), message.get("subject"),
                    message.get("text"), message.get("html"), json.dumps(message.get("headers")),
                    json.dumps(message.get("attachments")), json.dumps(message, separators=(",", ":")),
                ))
    return {"status": "stored" if email_id else "event_stored"}


@app.get("/api/emails")
def list_emails(limit: int = 50, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    require_monitor_token(authorization)
    limit = max(1, min(limit, 200))
    with database() as db:
        rows = db.execute("""SELECT email_id, received_at, sender, recipients_json, subject
                            FROM inbound_emails ORDER BY received_at DESC LIMIT ?""", (limit,)).fetchall()
    return {"emails": [dict(row) for row in rows]}


@app.get("/api/emails/{email_id}")
def get_email(email_id: str, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    require_monitor_token(authorization)
    with database() as db:
        row = db.execute("SELECT * FROM inbound_emails WHERE email_id = ?", (email_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "email not found")
    return dict(row)


@app.post("/api/emails/{email_id}/import", status_code=202)
async def import_email(email_id: str, authorization: str | None = Header(default=None)) -> dict[str, str]:
    """Fetch a retained Resend inbound email by ID and store it idempotently."""
    require_monitor_token(authorization)
    with database() as db:
        exists = db.execute("SELECT 1 FROM inbound_emails WHERE email_id = ?", (email_id,)).fetchone()
    if exists:
        return {"status": "duplicate"}

    message = await fetch_email(email_id)
    now = int(time.time())
    event_id = f"backfill:{email_id}"
    with database() as db:
        db.execute("INSERT OR IGNORE INTO webhook_events VALUES (?, ?, ?, ?)", (
            event_id, "email.backfill", now,
            json.dumps({"source": "manual_backfill", "email_id": email_id}, separators=(",", ":")),
        ))
        db.execute("""INSERT OR IGNORE INTO inbound_emails
            (email_id, event_id, received_at, sender, recipients_json, subject, text_body,
             html_body, headers_json, attachments_json, message_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", (
                email_id, event_id, now, message.get("from"), json.dumps(message.get("to")),
                message.get("subject"), message.get("text"), message.get("html"),
                json.dumps(message.get("headers")), json.dumps(message.get("attachments")),
                json.dumps(message, separators=(",", ":")),
            ))
    return {"status": "stored"}
