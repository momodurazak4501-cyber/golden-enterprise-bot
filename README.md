# GOLDEN ENTERPRISE Telegram Bot — starter

This is a starter deployment for a Telegram order-intake bot. It supports airtime and data order capture, sends orders to an admin for manual payment verification, and only submits airtime/data to SubAndGain after the admin presses Approve & fulfil.

## Important limitations
- Cable TV, electricity and education are shown as support/manual services and are NOT automatically purchased in this starter.
- There is no payment gateway or automatic bank-transfer verification. Admin must independently verify payment before approving.
- SQLite is included for a simple first test. Render's normal filesystem may be ephemeral; use a managed PostgreSQL database before relying on this for live customer orders.
- Configure a single Render instance. In-memory conversation state is for a starter only.
- Do not deploy with real customer payments until you have tested with the provider and reviewed security, data retention, refunds and customer support.

## Deploy on Render
1. Upload these project files to your private GitHub repository (the files must be at the repository root).
2. In Render choose New + → Web Service → connect the repository.
3. Build command: `pip install -r requirements.txt`
4. Start command: `gunicorn app:app --bind 0.0.0.0:$PORT --workers 1 --threads 4`
5. Add environment variables: TELEGRAM_BOT_TOKEN, ADMIN_CHAT_ID, SUBANDGAIN_USERNAME, SUBANDGAIN_API_KEY.
6. After deployment, copy the Render service URL.
7. Set Telegram webhook from a trusted terminal or API client using:
   `https://api.telegram.org/bot<TELEGRAM_BOT_TOKEN>/setWebhook?url=<RENDER_URL>/telegram/webhook&secret_token=<WEBHOOK_SECRET>`
   Keep the token and secret private. Do not paste them into public chats or GitHub.

## Admin chat ID
Use a private bot/chat-ID helper you trust, or temporarily add a protected `/myid` feature before launch. Do not use another person's account. The admin's numeric Telegram chat ID belongs in Render's ADMIN_CHAT_ID environment variable.

## SubAndGain integration
The published SubAndGain documentation describes GET endpoints for `airtime.php` and `data.php`, with credentials passed as query parameters. This app sends these requests only server-side. Because query parameters may be retained in provider/server logs, ask SubAndGain whether they offer a safer POST/header authentication method before processing significant funds. Never print full request URLs or credentials in logs.

The first release does not retry failed or pending transactions automatically. Check transaction status with SubAndGain before any manual retry to avoid duplicate fulfilment.
