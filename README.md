# LinkedIn Outreach Automation

This project is becoming a user-facing LinkedIn outreach product.

It now has two layers:

1. A Next.js dashboard for campaign setup, targeting, prospect review, and sending controls.
2. A Python/Playwright worker for LinkedIn search, session capture, and connection invites.

The current primary workflow is:

1. Configure the campaign in the web dashboard.
2. Review target companies, seniority, function, location, and invite copy.
3. Discover prospects through the worker.
4. Approve/reject prospects in the review queue.
5. Send approved LinkedIn connection invites with a company-personalized note.

The older scheduled-DM workflow is still present in `add_message.py` and `main.py`.

---

## Project Structure

```
.
├── app/              # Next.js product dashboard
├── package.json      # Vercel/frontend scripts
├── outreach.py       # Discover prospects and send connection invites
├── save_session.py   # One-time LinkedIn login; writes cookies to COOKIES_PATH
├── linkedin.py       # Playwright helpers for search, invites, DMs, and inbox scraping
├── db.py             # SQLite tables for outreach targets, scheduled DMs, conversations, drafts
├── main.py           # Legacy scheduler for due DMs and inbox draft generation
├── add_message.py    # Legacy CLI for scheduled DMs
├── requirements.txt
├── .env.example
└── .gitignore
```

---

## Setup

### 1. Install Web App Dependencies

```bash
npm install
```

### 2. Run The Dashboard

```bash
npm run dev
```

Open the URL printed by Next.js, usually `http://localhost:3000`.

The dashboard lets a user:

- connect/check LinkedIn session status
- select target companies
- tune role, location, and business-area filters, including GTM, growth, and revenue
- edit the invite message with a 300-character preview
- discover prospects
- approve/reject prospects
- cap invite sending per run
- see activity and send status

The dashboard is wired to the worker through Next API routes:

- `POST /api/connect-linkedin` — capture a LinkedIn session (`save_session.py`).
- `GET /api/session-status` — report whether a saved cookie file exists.
- `POST /api/discover` — run `outreach.py discover` for the selected companies.
- `GET /api/prospects` — read discovered targets back from the database.
- `PATCH /api/prospects` — persist approve/reject decisions.
- `POST /api/send` — send invites to approved targets via `outreach.py send`.

Prospects and their statuses live in the worker's SQLite database (the single
source of truth); campaign configuration (companies, filters, cap, template)
is persisted in browser local storage. Successful sends are also appended to
`OUTREACH_SPREADSHEET_PATH` as a CSV with `Company Name`, `Person Name`, and
`Who reached out` columns. For a multi-user production deployment, replace
SQLite with Postgres through Supabase, Neon, or another hosted database.

### 3. Install Worker Dependencies

Use a virtual environment. The API runner (`scripts/run-python.mjs`) automatically
prefers `.venv/bin/python`, and recent Python builds (e.g. Homebrew's) refuse a
global `pip install` under PEP 668.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m playwright install chromium
```

### 4. Configure Worker Environment

```bash
cp .env.example .env
```

Fill in:

```dotenv
LINKEDIN_EMAIL=your_email@example.com
LINKEDIN_PASSWORD=your_password_here
COOKIES_PATH=cookies.json
DB_PATH=scheduler.db
MAX_INVITES_PER_RUN=5
WORKER_HEADLESS=false
OUTREACH_SPREADSHEET_PATH=outreach_spreadsheet.csv
OUTREACH_REACHED_OUT_BY=Saksham
OUTREACH_SEND_CHANNEL=invite
INMAIL_SUBJECT_TEMPLATE=Quick question for {{company}}
```

### 5. Save LinkedIn Session

```bash
python3 save_session.py
```

A browser opens for LinkedIn login. Complete CAPTCHA or 2FA manually if LinkedIn asks. Cookies are saved to `cookies.json`.

---

## Vercel Deployment Shape

Deploy the Next.js dashboard to Vercel.

Do not run long-lived LinkedIn browser automation directly inside Vercel serverless routes. Use Vercel for the user product and run the Python/Playwright worker separately on Railway, Render, Fly.io, a VPS, or a local machine.

Recommended production architecture:

```text
Vercel dashboard
  -> hosted Postgres database
  -> background worker queue
  -> Python Playwright worker
  -> LinkedIn
```

The dashboard in `app/` is ready for Vercel as a frontend, and its actions are
wired to the API routes above. The remaining production step is running the
Python/Playwright worker on a non-serverless host and pointing those routes at a
durable database instead of local SQLite.

---

## Target Outreach

Target companies are supplied by the user. There is no built-in demo company
list and no placeholder people.

The default outreach body is:

```text
Hey, I'm Saksham from SJSU! We're continuing our consulting program this Spring through the Marketing Association and would love to see if [Company] is open to being a client. We've worked with Tesla, LinkedIn, Adobe & more. Happy to share details!
```

### Discover Prospects

```bash
python3 outreach.py discover --companies "Acme AI,Bay Robotics" --max-pages 1
```

Or use a text file with one company per line:

```bash
python3 outreach.py discover --companies-file companies.txt --max-pages 1
```

This searches LinkedIn people results and inserts matching profiles into `outreach_targets` with status `pending`.
The dashboard passes its edited message body into discovery; from the CLI you can
do the same with `--message-template`.

### Check Queue Counts

```bash
python3 outreach.py status
```

### Inspect / Update Targets (used by the dashboard)

```bash
python3 outreach.py export                       # print all targets as JSON
python3 outreach.py set-status --id 12 --status approved
```

The dashboard approves prospects (status `approved`) before sending. `send`
defaults to `pending` targets for CLI use; pass `--status approved` to match the
dashboard's send button:

```bash
python3 outreach.py send --status approved --limit 5
```

To use Premium/InMail-style profile messages instead of connection invites:

```bash
python3 outreach.py send --status approved --limit 5 --channel inmail --subject-template "Quick question for {{company}}"
```

### Dry Run Sending

```bash
python3 outreach.py send --limit 5 --dry-run
```

### Send Connection Invites

```bash
python3 outreach.py send --limit 5
```

Or discover and send in one run:

```bash
python3 outreach.py run --companies-file companies.txt --max-pages 1 --limit 5
```

`MAX_INVITES_PER_RUN` defaults the send cap. The script reuses one authenticated
LinkedIn worker page for the whole batch, then waits 20-45 seconds between
successful send attempts. If `WORKER_HEADLESS=true`, the worker runs without a
visible Chrome window, though LinkedIn may challenge headless sessions more
aggressively. Premium/InMail sending uses LinkedIn's normal profile UI, so a
target is marked `skipped` when LinkedIn does not show a Message/InMail action
for that profile.

After each successful send, `outreach.py` appends a row to the configured
spreadsheet CSV:

```text
Company Name,Person Name,Who reached out
Acme AI,Jane Smith,Saksham
```

---

## Legacy Scheduled DMs

Queue a DM:

```bash
python3 add_message.py \
    --recipient "https://www.linkedin.com/in/johndoe/" \
    --message "Hey, great to connect!" \
    --send_at "2026-07-10 09:30:00"
```

Run the scheduler:

```bash
python3 main.py
```

---

## Notes

- LinkedIn UI selectors can change. If discovery or sending starts failing, update selectors in `linkedin.py`.
- Connection invites may be skipped if LinkedIn shows the profile is already pending, already connected, or no Connect action is available.
- Keep outreach volume low and targeted. The default cap is intentionally conservative.
- `.env`, `cookies.json`, and `scheduler.db` are ignored by git.
