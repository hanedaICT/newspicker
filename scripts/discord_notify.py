"""Discord Webhookによる品質警告通知。"""
import json
import os
import urllib.request


def send_discord_message(message: str) -> bool:
    """通知に成功した場合はTrue、失敗した場合はFalseを返す。"""
    url = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    if not url:
        print("[Discord] Webhook URLが未設定です")
        return False

    if not message or not message.strip():
        print("[Discord] 通知内容が空です")
        return False

    if len(message.encode("utf-16-le")) // 2 > 2000:
        print("[Discord] 通知内容が文字数制限を超えています")
        return False

    try:
        payload = json.dumps({
            "content": message,
            "allowed_mentions": {"parse": []},
        }, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            url,
            data=payload,
            headers={
                "Content-Type": "application/json",
                "User-Agent": "newspicker/0.1",
            },
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=15) as response:
            return 200 <= response.status < 300
    except Exception as exc:
        print(f"[Discord] 通知エラー: {type(exc).__name__}")
        return False
