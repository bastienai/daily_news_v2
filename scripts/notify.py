import json
import os
import smtplib
from email.mime.text import MIMEText
from pathlib import Path
from urllib.parse import quote
from urllib.request import urlopen

DATA_FILE = Path("docs/data/latest.json")
SITE_URL = os.getenv("SITE_URL", "https://bastienai.github.io/News/")


def build_digest(data: dict, limit: int = 8) -> str:
    items = data.get("items", [])[:limit]
    date_str = data.get("date", "")
    lines = [
        f"📰 Daily News Digest ({date_str})",
        f"Total: {data.get('total', 0)} items",
        "",
    ]
    for i, item in enumerate(items, 1):
        lines.append(f"{i}. [{item.get('topic', 'News')}] {item.get('title', '')}")
        lines.append(f"   {item.get('source', '')}: {item.get('url', '')}")
    lines.append("")
    lines.append(f"Full dashboard: {SITE_URL}")
    return "\n".join(lines)


def send_email(subject: str, body: str):
    smtp_host = os.getenv("SMTP_HOST", "smtp.gmail.com")
    smtp_port = int(os.getenv("SMTP_PORT", "465"))
    smtp_user = os.getenv("SMTP_USER", "")
    smtp_pass = os.getenv("SMTP_PASS", "")
    mail_to = os.getenv("NOTIFY_EMAIL_TO", "")

    if not all([smtp_user, smtp_pass, mail_to]):
        print("Email secrets not set; skipping email notification.")
        return

    msg = MIMEText(body, "plain", "utf-8")
    msg["Subject"] = subject
    msg["From"] = smtp_user
    msg["To"] = mail_to

    with smtplib.SMTP_SSL(smtp_host, smtp_port) as server:
        server.login(smtp_user, smtp_pass)
        server.sendmail(smtp_user, [mail_to], msg.as_string())
    print("Email notification sent.")


def send_whatsapp(body: str):
    phone = os.getenv("WHATSAPP_PHONE", "")
    apikey = os.getenv("WHATSAPP_APIKEY", "")
    if not phone or not apikey:
        print("WhatsApp secrets not set; skipping WhatsApp notification.")
        return

    short_msg = body[:900]
    url = (
        f"https://api.callmebot.com/whatsapp.php"
        f"?phone={quote(phone)}&text={quote(short_msg)}&apikey={quote(apikey)}"
    )
    with urlopen(url, timeout=20) as resp:
        print(f"WhatsApp notification status: {resp.status}")


def main():
    if not DATA_FILE.exists():
        print("latest.json not found.")
        return
    data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    body = build_digest(data)
    subject = f"Daily News Digest - {data.get('date', '')}"
    send_email(subject, body)
    send_whatsapp(body)


if __name__ == "__main__":
    main()