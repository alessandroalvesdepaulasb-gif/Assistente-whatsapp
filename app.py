import hashlib
import hmac
import os
import threading
from collections import defaultdict, deque

import anthropic
import requests
from dotenv import load_dotenv
from flask import Flask, request

load_dotenv()

VERIFY_TOKEN = os.environ["VERIFY_TOKEN"]
WHATSAPP_TOKEN = os.environ["WHATSAPP_TOKEN"]
PHONE_NUMBER_ID = os.environ["PHONE_NUMBER_ID"]
APP_SECRET = os.environ.get("APP_SECRET", "")
ALLOWED_NUMBERS = {n.strip() for n in os.environ.get("ALLOWED_NUMBERS", "").split(",") if n.strip()}
MODEL = os.environ.get("CLAUDE_MODEL", "claude-sonnet-5-5")
MAX_HISTORY = 20

SYSTEM_PROMPT = (
    "Você é meu assistente pessoal no WhatsApp. Responda em português do Brasil, "
    "de forma curta, clara e simpática, como numa conversa de WhatsApp. "
    "Evite textos longos e formatação pesada. Ajude com dúvidas, ideias, resumos, "
    "anotações e organização do dia. Se não souber algo, diga que não sabe."
)

app = Flask(__name__)
claude = anthropic.Anthropic()

history = defaultdict(lambda: deque(maxlen=MAX_HISTORY))
seen_ids = deque(maxlen=500)


def send_whatsapp(to, text):
    url = f"https://graph.facebook.com/v21.0/{PHONE_NUMBER_ID}/messages"
    headers = {"Authorization": f"Bearer {WHATSAPP_TOKEN}"}
    for i in range(0, len(text), 4000):
        payload = {
            "messaging_product": "whatsapp",
            "to": to,
            "type": "text",
            "text": {"body": text[i : i + 4000]},
        }
        r = requests.post(url, json=payload, headers=headers, timeout=15)
        if not r.ok:
            print("Erro ao enviar:", r.status_code, r.text)


def ask_claude(user, text):
    history[user].append({"role": "user", "content": text})
    msgs = list(history[user])
    while msgs and msgs[0]["role"] != "user":
        msgs.pop(0)
    resp = claude.messages.create(
        model=MODEL,
        max_tokens=1000,
        system=SYSTEM_PROMPT,
        messages=msgs,
    )
    answer = "".join(b.text for b in resp.content if b.type == "text").strip()
    history[user].append({"role": "assistant", "content": answer})
    return answer or "Não consegui responder agora. Tenta de novo?"


def handle_message(sender, text):
    try:
        send_whatsapp(sender, ask_claude(sender, text))
    except Exception as e:
        print("Erro:", e)
        send_whatsapp(sender, "Deu um erro aqui. Tenta de novo em instantes.")


def valid_signature(raw, header):
    if not APP_SECRET:
        return True
    expected = "sha256=" + hmac.new(APP_SECRET.encode(), raw, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header or "")


@app.get("/webhook")
def verify():
    if (
        request.args.get("hub.mode") == "subscribe"
        and request.args.get("hub.verify_token") == VERIFY_TOKEN
    ):
        return request.args.get("hub.challenge", ""), 200
    return "Forbidden", 403


@app.post("/webhook")
def receive():
    if not valid_signature(request.get_data(), request.headers.get("X-Hub-Signature-256")):
        return "Invalid signature", 403

    data = request.get_json(silent=True) or {}
    for entry in data.get("entry", []):
        for change in entry.get("changes", []):
            for msg in change.get("value", {}).get("messages", []):
                if msg["id"] in seen_ids:
                    continue
                seen_ids.append(msg["id"])

                sender = msg["from"]
                if ALLOWED_NUMBERS and sender not in ALLOWED_NUMBERS:
                    continue

                if msg.get("type") == "text":
                    text = msg["text"]["body"]
                else:
                    text = None
                    send_whatsapp(sender, "Por enquanto só entendo mensagens de texto.")

                if text:
                    threading.Thread(target=handle_message, args=(sender, text)).start()
    return "OK", 200


@app.get("/")
def health():
    return "Assistente no ar", 200


if __name__ == "__main__":
    app.run(port=int(os.environ.get("PORT", 5000)))
