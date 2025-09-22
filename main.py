import os
import json
import smtplib
import ssl
from email.message import EmailMessage
from typing import Any, Dict

# Environment
SMTP_HOST = os.environ.get("SMTP_HOST")
SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
SMTP_USER = os.environ.get("SMTP_USER")
SMTP_PASS = os.environ.get("SMTP_PASS")
SMTP_FROM = os.environ.get("SMTP_FROM", SMTP_USER)


class BadRequest(Exception):
    pass


def _parse_event(event: Any) -> Dict[str, Any]:
    # Supports API Gateway HTTP API v2.0 or direct invoke (raw dict)
    if isinstance(event, dict) and event.get("version") == "2.0" and "requestContext" in event:
        body = event.get("body") or "{}"
        try:
            payload = json.loads(body)
        except json.JSONDecodeError as e:
            raise BadRequest("Invalid JSON body") from e
    else:
        # Direct invocation
        payload = event if isinstance(event, dict) else {}

    to = payload.get("to")
    subject = payload.get("subject")
    text = payload.get("text")
    html = payload.get("html")
    reply_to = payload.get("replyTo")

    if not to or not subject or not (text or html):
        raise BadRequest("Require { to, subject, text|html }")
    return {"to": to, "subject": subject, "text": text, "html": html, "replyTo": reply_to}


def _send_smtp(dto: Dict[str, Any]) -> Dict[str, Any]:
    if not (SMTP_HOST and SMTP_USER and SMTP_PASS):
        raise RuntimeError("Missing SMTP environment vars (SMTP_HOST, SMTP_USER, SMTP_PASS)")

    msg = EmailMessage()
    msg["Subject"] = dto["subject"]
    msg["From"] = SMTP_FROM
    # Accept list or comma string
    recipients = dto["to"] if isinstance(dto["to"], list) else [dto["to"]]
    msg["To"] = ", ".join(recipients)
    if dto.get("replyTo"):
        msg["Reply-To"] = dto["replyTo"]

    if dto.get("html") and dto.get("text"):
        msg.set_content(dto["text"])
        msg.add_alternative(dto["html"], subtype="html")
    elif dto.get("html"):
        msg.set_content("HTML email")  # fallback text
        msg.add_alternative(dto["html"], subtype="html")
    else:
        msg.set_content(dto["text"])

    use_ssl = SMTP_PORT == 465
    if use_ssl:
        context = ssl.create_default_context()
        with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, context=context) as server:
            server.login(SMTP_USER, SMTP_PASS)
            resp = server.send_message(msg)
    else:
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT) as server:
            server.ehlo()
            server.starttls(context=ssl.create_default_context())
            server.ehlo()
            server.login(SMTP_USER, SMTP_PASS)
            resp = server.send_message(msg)

    # smtplib returns a dict of {recipient: error} for failures; empty dict means success
    rejected = list(resp.keys()) if isinstance(resp, dict) else []
    accepted = [] if rejected else recipients
    # message-id is auto-generated in header
    message_id = msg.get("Message-ID")
    return {"messageId": message_id, "accepted": accepted, "rejected": rejected}


def _success(body: dict, status_code: int = 200):
    return {
        "statusCode": status_code,
        "headers": {"content-type": "application/json"},
        "body": json.dumps(body),
    }


def _error(msg: str, status_code: int = 400):
    return _success({"ok": False, "error": msg}, status_code)


def handler(event, context):
    try:
        dto = _parse_event(event)
        result = _send_smtp(dto)
        return _success({"ok": True, **result}, 200)
    except BadRequest as e:
        return _error(str(e), 400)
    except Exception as e:
        return _error(f"Internal error: {str(e)}", 500)