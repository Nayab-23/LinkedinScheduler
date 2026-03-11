# LinkedIn DM Scheduler

Automatically sends LinkedIn direct messages at scheduled times.
Uses Playwright for browser automation, APScheduler for the job loop, and SQLite for the message queue.

---

## Project structure

```
.
├── main.py           # Scheduler — polls the queue every 60 s and sends due messages
├── save_session.py   # One-time login script — run this before main.py
├── add_message.py    # CLI — add a new scheduled DM to the queue
├── linkedin.py       # Playwright helpers: save_session(), send_dm()
├── queue.py          # SQLite queue: init_db(), add_message(), get_due_messages(), mark_status()
├── requirements.txt
├── .env.example      # Template — copy to .env and fill in your credentials
└── .gitignore        # Excludes .env, cookies.json, scheduler.db
```

---

## Prerequisites

- Python 3.11 or newer
- A LinkedIn account
- Only 1st-degree connections can receive DMs

---

## Setup

### 1. Install Python dependencies

```bash
pip install -r requirements.txt
```

### 2. Install the Playwright browser

```bash
playwright install chromium
```

### 3. Configure environment variables

```bash
cp .env.example .env
```

Open `.env` and fill in your details:

```dotenv
LINKEDIN_EMAIL=your_email@example.com
LINKEDIN_PASSWORD=your_password_here
COOKIES_PATH=cookies.json
DB_PATH=scheduler.db
```

> **Security note:** `.env` and `cookies.json` are listed in `.gitignore` and will never be committed. Do not share these files.

### 4. Log in and save your session (run once)

```bash
python save_session.py
```

A real browser window opens. LinkedIn is loaded and your credentials are filled in automatically. If LinkedIn shows a CAPTCHA or a two-factor authentication prompt, complete it manually in the browser — the script waits up to 30 seconds. Once the feed loads, the session cookies are written to `cookies.json` and the browser closes.

> Re-run `save_session.py` any time `main.py` logs a `CRITICAL` "Session expired" message.

---

## Scheduling a message

Use `add_message.py` to queue a DM. All times are interpreted as **UTC**.

```bash
python add_message.py \
    --recipient "https://www.linkedin.com/in/johndoe/" \
    --message   "Hey, great to connect!" \
    --send_at   "2024-03-15 09:30:00"
```

Accepted `--send_at` formats:

| Format | Example |
|--------|---------|
| `YYYY-MM-DD HH:MM:SS` | `2024-03-15 09:30:00` |
| `YYYY-MM-DD HH:MM` | `2024-03-15 09:30` |
| `YYYY-MM-DDTHH:MM:SS` | `2024-03-15T09:30:00` |
| `YYYY-MM-DDTHH:MM` | `2024-03-15T09:30` |

On success you will see:

```
  Message queued successfully!

  ID         : 1
  Recipient  : https://www.linkedin.com/in/johndoe/
  Send at    : 2024-03-15 09:30:00 UTC  (in 2 days 4 hours 15 minutes)
  Message    : Hey, great to connect!
```

---

## Running the scheduler

```bash
python main.py
```

The scheduler:
1. Validates all required environment variables and exits immediately if any are missing.
2. Creates `scheduler.db` (if it does not exist).
3. Fires an initial poll right away, then polls every **60 seconds**.
4. For each due message: opens a headless browser, sends the DM, marks the row `sent` or `failed`.
5. Runs until you press **Ctrl-C** or send `SIGTERM`.

Sample log output:

```
2024-03-15 09:29:00  INFO      scheduler — Initialising database at 'scheduler.db'.
2024-03-15 09:29:00  INFO      scheduler — Database ready.
2024-03-15 09:29:00  INFO      scheduler — Scheduler started (account: you@example.com, poll interval: 60s). Press Ctrl-C to stop.
2024-03-15 09:29:00  INFO      scheduler — Polling for due messages…
2024-03-15 09:29:00  INFO      scheduler — No messages due — nothing to send.
2024-03-15 09:30:00  INFO      scheduler — Polling for due messages…
2024-03-15 09:30:00  INFO      scheduler — 1 message(s) due.
2024-03-15 09:30:00  INFO      scheduler — [id=1] Sending to 'https://www.linkedin.com/in/johndoe/' (scheduled 2024-03-15T09:30:00+00:00)…
2024-03-15 09:30:08  INFO      linkedin  — DM sent to https://www.linkedin.com/in/johndoe/
2024-03-15 09:30:08  INFO      scheduler — [id=1] Sent successfully.
```

---

## Troubleshooting

| Symptom | Fix |
|---------|-----|
| `CRITICAL Session expired` in logs | Run `python save_session.py` again to refresh cookies |
| `login_failed.png` created | Check credentials in `.env`; look at the screenshot for CAPTCHA or 2FA |
| `Message button not found` | Recipient may not be a 1st-degree connection |
| `Missing required environment variable(s)` | Ensure `.env` exists and all four variables are set |
| Playwright browser not found | Run `playwright install chromium` |

---

## Security

- Credentials are loaded exclusively via `python-dotenv` (`load_dotenv()`) — no file is ever opened or read directly.
- `LINKEDIN_EMAIL`, `LINKEDIN_PASSWORD`, `cookies.json`, and `scheduler.db` are all excluded from version control via `.gitignore`.
- The scheduler runs headlessly with no stored plaintext passwords at runtime — only session cookies are used after the initial login.
