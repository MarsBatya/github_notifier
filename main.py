import hashlib
import hmac
import logging
import os
from typing import Literal, cast

import requests
import ujson as json
from dotenv import load_dotenv
from flask import Flask, abort, request, session

log = logging.getLogger(__name__)


def verify_signature(
    payload_body: bytes,
    secret_token: str,
    signature_header: str | None,
) -> bool:
    """Verify that the payload was sent from GitHub by validating SHA256."""
    if not signature_header:
        return False

    hash_object = hmac.new(
        secret_token.encode("utf-8"),
        msg=payload_body,
        digestmod=hashlib.sha256,
    )
    expected_signature = "sha256=" + hash_object.hexdigest()

    if not hmac.compare_digest(expected_signature, signature_header):
        return False

    return True


def send_telegram_message(token: str, chat_id: str, message: str) -> bool:
    """Send a message to a Telegram chat using the provided token and chat ID."""
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {"chat_id": chat_id, "text": message, "parse_mode": "Markdown"}

    try:
        response = requests.post(url, json=payload, timeout=10)
        response.raise_for_status()
        return True
    except requests.exceptions.RequestException as e:
        log.warning("Error sending Telegram message: %s", e)
        return False


def format_push_message(data: dict) -> str:
    """Format push event data into a readable message."""
    repo_name = data["repository"]["name"]
    repo_url = data["repository"]["html_url"]
    pusher = data["pusher"]["name"]
    ref = data["ref"].replace("refs/heads/", "")

    # Get commit information
    commits = data["commits"]
    commit_count = len(commits)

    message = f"🔄 *New* [Push]({data['compare']}) *to* [{repo_name}]({repo_url})\n\n"
    message += f"🌿 Branch: `{ref}`\n"
    message += f"👤 Pushed by: {pusher}\n"
    message += f"📝 Commits: {commit_count}\n\n"

    # Add commit details (limit to 5 most recent)
    for _, commit in enumerate(commits[:5]):
        short_sha = commit["id"][:7]
        message_text = commit["message"].split("\n")[0]  # First line only
        author = commit["author"]["name"]
        commit_url = commit["url"]

        message += f"• [{short_sha}]({commit_url}) {message_text} - {author}\n"
        for emoji, files in {
            "❌": commit["removed"],
            "✏️": commit["modified"],
            "🆕": commit["added"],
        }.items():
            for filename in files[:15]:
                message += f"    {emoji} `{filename}`\n"
            if len(files) > 15:
                message += f"    {emoji} ... and {len(files) - 15} more files\n"

    if len(commits) > 5:
        message += f"... and {len(commits) - 5} more commits\n"

    return message[:4090]


# @app.route("/webhook", methods=["POST"])
def github_webhook() -> Literal["OK"]:
    # Verify the request signature
    signature_header = request.headers.get("X-Hub-Signature-256")

    webhook_secret = session.get("webhook_secret")
    if webhook_secret:
        if not verify_signature(request.data, webhook_secret, signature_header):
            abort(401)

    token: str = session.get("telegram_bot_token", "")
    chat_id: str = session.get("telegram_chat_id", "")

    # Get the event type
    event_type = request.headers.get("X-GitHub-Event")

    data = cast(dict, request.json)

    if event_type == "push":
        log.warning("received push event")

        with open("latest_event.json", "w", encoding="utf-8") as file:
            json.dump(data, file, ensure_ascii=False, indent=4)

        # Skip if it's a delete event (when ref is deleted)
        if data.get("deleted"):
            return "OK"

        # Format and send message
        message = format_push_message(data)

        if send_telegram_message(token, chat_id, message):
            log.warning("Notification sent successfully")
        else:
            log.warning("Failed to send notification")

    elif event_type == "ping":
        # GitHub sends a ping event when webhook is first created
        message = (
            f"✅ Webhook connected successfully for repository: "
            f"{data['repository']['name']}"
        )
        send_telegram_message(token, chat_id, message)

    return "OK"


# @app.route("/health", methods=["GET"])
def health_check() -> str:
    return "Webhook server is running!"


def main() -> None:
    load_dotenv()

    app = Flask(__name__)

    app.route("/health", methods=["GET"])(health_check)
    app.route("/webhook", methods=["POST"])(github_webhook)

    # Configuration - set these as environment variables
    webhook_secret = os.environ.get("GITHUB_WEBHOOK_SECRET")
    telegram_bot_token = os.environ.get("TELEGRAM_BOT_TOKEN")
    telegram_chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    telegram_bot_username = os.environ.get("TELEGRAM_BOT_USERNAME")
    port = int(os.environ.get("PORT", 5000))
    log.warning(f"Bot: @{telegram_bot_username} is ready to send messages")

    @app.before_request
    def load_session() -> None:
        session["telegram_bot_token"] = telegram_bot_token
        session["telegram_chat_id"] = telegram_chat_id
        session["telegram_bot_username"] = telegram_bot_username
        session["webhook_secret"] = webhook_secret

    # Check if required environment variables are set
    if not all([telegram_bot_token, telegram_chat_id]):
        log.warning("Error: Missing required environment variables")
        log.warning("Please set: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID")
        exit(1)

    app.secret_key = os.urandom(24)

    # might need to tweak ufw for it to be accessible
    # ufw allow 5000

    app.run(host="0.0.0.0", port=port, debug=False)  # noqa: S104


if __name__ == "__main__":
    main()
