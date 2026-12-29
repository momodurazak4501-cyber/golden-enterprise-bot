import os, json, sqlite3, logging, urllib.parse
from datetime import datetime, timezone
from flask import Flask, request, jsonify
import requests

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("golden-enterprise")
app = Flask(__name__)

BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
ADMIN_CHAT_ID = os.environ.get("ADMIN_CHAT_ID", "")
SUBANDGAIN_USERNAME = os.environ.get("SUBANDGAIN_USERNAME", "")
SUBANDGAIN_API_KEY = os.environ.get("SUBANDGAIN_API_KEY", "")
WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET", "")
DB_PATH = os.environ.get("DB_PATH", "orders.db")
TG_API = f"https://api.telegram.org/bot{BOT_TOKEN}" if BOT_TOKEN else ""
SAG_API = "https://subandgain.com/api"

# In-memory conversation state is suitable for the initial single-instance prototype.
# Use persistent storage before scaling to multiple instances.
states = {}

def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("""CREATE TABLE IF NOT EXISTS orders (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id TEXT NOT NULL, username TEXT, service TEXT NOT NULL,
        network TEXT, phone TEXT, amount TEXT, data_plan TEXT,
        status TEXT NOT NULL DEFAULT 'AWAITING_ADMIN',
        provider_tx TEXT, created_at TEXT NOT NULL
    )""")
    return conn

def tg(method, payload):
    if not TG_API:
        log.warning("Telegram token is not configured")
        return {}
    r = requests.post(f"{TG_API}/{method}", json=payload, timeout=20)
    r.raise_for_status()
    return r.json()

def send(chat_id, text, keyboard=None):
    payload = {"chat_id": chat_id, "text": text}
    if keyboard:
        payload["reply_markup"] = {"inline_keyboard": keyboard}
    return tg("sendMessage", payload)

def main_menu(chat_id):
    send(chat_id, "Welcome to GOLDEN ENTERPRISE!\nChoose a service below.", [
        [{"text":"📱 Airtime", "callback_data":"service:airtime"}, {"text":"🌐 Data", "callback_data":"service:data"}],
        [{"text":"📺 Cable TV", "callback_data":"service:cable"}, {"text":"⚡ Electricity", "callback_data":"service:electricity"}],
        [{"text":"🎓 Education", "callback_data":"service:education"}, {"text":"☎️ Support", "callback_data":"service:support"}]
    ])

def provider_get(path, params):
    # SubAndGain's published documentation uses GET query parameters.
    # Credentials are added only server-side and are never logged or sent to Telegram.
    if not SUBANDGAIN_USERNAME or not SUBANDGAIN_API_KEY:
        raise RuntimeError("SubAndGain credentials are not configured on the server")
    safe_params = dict(params)
    safe_params.update({"username": SUBANDGAIN_USERNAME, "apiKey": SUBANDGAIN_API_KEY})
    response = requests.get(f"{SAG_API}/{path}", params=safe_params, timeout=30)
    response.raise_for_status()
    return response.json()

def create_order(chat_id, user, service, fields):
    conn = db()
    cur = conn.execute("""INSERT INTO orders
      (chat_id, username, service, network, phone, amount, data_plan, created_at)
      VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
      (str(chat_id), user or "", service, fields.get("network"), fields.get("phone"),
       fields.get("amount"), fields.get("data_plan"), datetime.now(timezone.utc).isoformat()))
    order_id = cur.lastrowid
    conn.commit(); conn.close()
    return order_id

def admin_notify(order_id, chat_id, service, fields):
    if not ADMIN_CHAT_ID:
        return
    summary = (f"New GOLDEN ENTERPRISE order #{order_id}\nService: {service}\n"
               f"Customer chat: {chat_id}\nNetwork: {fields.get('network','-')}\n"
               f"Phone: {fields.get('phone','-')}\nAmount: {fields.get('amount','-')}\n"
               f"Data plan code: {fields.get('data_plan','-')}\n\n"
               "Check payment independently before approving.")
    send(ADMIN_CHAT_ID, summary, [[{"text":"Approve & fulfil", "callback_data":f"approve:{order_id}"},
                                  {"text":"Reject", "callback_data":f"reject:{order_id}"}]])

def fulfil(order_id):
    conn = db(); row = conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
    if not row:
        conn.close(); raise ValueError("Order not found")
    if row["status"] != "AWAITING_ADMIN":
        conn.close(); raise ValueError("Order is not awaiting approval")
    # Only airtime and data are enabled for API fulfilment in this first release.
    if row["service"] == "airtime":
        result = provider_get("airtime.php", {"network":row["network"], "phoneNumber":row["phone"], "amount":row["amount"]})
    elif row["service"] == "data":
        result = provider_get("data.php", {"network":row["network"], "phoneNumber":row["phone"], "dataPlan":row["data_plan"]})
    else:
        conn.close(); raise ValueError("This service is not enabled for automatic API fulfilment yet")
    status = str(result.get("status", "")).lower()
    txid = str(result.get("trans_id", ""))
    # Pending stays pending; only provider-approved transactions are marked complete.
    new_status = "APPROVED" if status == "approved" else ("PROVIDER_PENDING" if status == "pending" else "PROVIDER_REVIEW")
    conn.execute("UPDATE orders SET status=?, provider_tx=? WHERE id=?", (new_status, txid, order_id))
    conn.commit(); conn.close()
    return row, result, new_status

@app.get("/")
def health():
    return jsonify({"service":"GOLDEN ENTERPRISE Telegram bot", "status":"running"})

@app.post("/telegram/webhook")
def telegram_webhook():
    if WEBHOOK_SECRET and request.headers.get("X-Telegram-Bot-Api-Secret-Token") != WEBHOOK_SECRET:
        return "forbidden", 403
    update = request.get_json(silent=True) or {}
    try:
        if "message" in update:
            msg = update["message"]; chat_id = msg["chat"]["id"]
            text = (msg.get("text") or "").strip()
            user = msg.get("from", {}).get("username", "")
            if text == "/myid":
                send(chat_id, f"Your Telegram numeric chat ID is: {chat_id}\nKeep this private and put it in Render as ADMIN_CHAT_ID.")
            elif text in ("/start", "/menu"):
                states.pop(str(chat_id), None); main_menu(chat_id)
            elif str(chat_id) in states:
                state = states[str(chat_id)]
                state["fields"][state["step"]] = text
                flow = ["network", "phone"] + (["amount"] if state["service"] == "airtime" else ["data_plan"])
                idx = flow.index(state["step"])
                if idx + 1 < len(flow):
                    state["step"] = flow[idx+1]
                    prompts = {"network":"Enter network exactly as MTN, GLO, AIRTEL or 9MOBILE:",
                               "phone":"Enter recipient phone number:",
                               "amount":"Enter airtime amount in naira:",
                               "data_plan":"Enter the SubAndGain data plan code:"}
                    send(chat_id, prompts[state["step"]])
                else:
                    fields = state["fields"]
                    order_id = create_order(chat_id, user, state["service"], fields)
                    states.pop(str(chat_id), None)
                    send(chat_id, f"Order #{order_id} received and sent for review. Do not make another payment until you receive instructions. An administrator will verify payment before fulfilment.")
                    admin_notify(order_id, chat_id, state["service"], fields)
            else:
                send(chat_id, "Please use /start to open the GOLDEN ENTERPRISE menu.")
        elif "callback_query" in update:
            cq = update["callback_query"]; chat_id = cq["message"]["chat"]["id"]
            data = cq.get("data", ""); tg("answerCallbackQuery", {"callback_query_id":cq["id"]})
            if data.startswith("service:"):
                service = data.split(":",1)[1]
                if service in ("airtime", "data"):
                    states[str(chat_id)] = {"service":service, "step":"network", "fields":{}}
                    send(chat_id, "Enter network exactly as MTN, GLO, AIRTEL or 9MOBILE:")
                elif service == "support":
                    send(chat_id, "For assistance, contact GOLDEN ENTERPRISE on WhatsApp: +2348103679468")
                else:
                    send(chat_id, "This service is not enabled for automated orders yet. Please contact support: +2348103679468")
            elif data.startswith("approve:"):
                if str(chat_id) != str(ADMIN_CHAT_ID):
                    send(chat_id, "You are not authorised to approve orders.")
                else:
                    oid = int(data.split(":",1)[1])
                    try:
                        row, result, status = fulfil(oid)
                        send(ADMIN_CHAT_ID, f"Order #{oid}: provider response status = {status}; transaction = {result.get('trans_id','not supplied')}. Check provider status before confirming to customer.")
                        send(row["chat_id"], f"Update for order #{oid}: {status}. If pending, wait for confirmation before retrying.")
                    except Exception as exc:
                        log.exception("Fulfilment failed")
                        send(ADMIN_CHAT_ID, f"Order #{oid} was not confirmed as successful. Review it manually. Reason: {str(exc)[:250]}")
            elif data.startswith("reject:"):
                if str(chat_id) == str(ADMIN_CHAT_ID):
                    oid = int(data.split(":",1)[1]); conn=db()
                    row=conn.execute("SELECT chat_id FROM orders WHERE id=?",(oid,)).fetchone()
                    if row:
                        conn.execute("UPDATE orders SET status='REJECTED' WHERE id=? AND status='AWAITING_ADMIN'",(oid,)); conn.commit()
                        send(row["chat_id"], f"Your order #{oid} was not approved. Please contact support for help.")
                    conn.close(); send(ADMIN_CHAT_ID, f"Order #{oid} marked rejected if it was awaiting approval.")
    except Exception:
        log.exception("Webhook processing failed")
    return "ok", 200

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "10000")))
