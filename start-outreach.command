#!/bin/bash
#
# Double-click launcher for the LinkedIn Outreach Console.
#
# First run: sets up everything and asks for the LinkedIn login once.
# Every run after: just starts the dashboard and opens it in the browser.
#
# For a non-technical user: double-click this file. A Terminal window opens,
# does its thing, and your browser opens to the dashboard. Leave the Terminal
# window open while you use the app; close it when you're done.

cd "$(dirname "$0")" || exit 1

echo "=============================================="
echo "   LinkedIn Outreach Console — starting up"
echo "=============================================="
echo

# --- Check the two things this script can't install for you ------------------
if ! command -v node >/dev/null 2>&1; then
  echo "❌ Node.js is not installed."
  echo "   Install it once from: https://nodejs.org  (choose the LTS button),"
  echo "   then double-click this file again."
  echo
  read -r -p "Press Return to close." _
  exit 1
fi
if ! command -v python3 >/dev/null 2>&1; then
  echo "❌ Python 3 is not installed."
  echo "   Install it once from: https://www.python.org/downloads/ ,"
  echo "   then double-click this file again."
  echo
  read -r -p "Press Return to close." _
  exit 1
fi

# --- One-time: Python environment + browser ----------------------------------
if [ ! -d .venv ]; then
  echo "First-time setup: installing the worker (this takes a few minutes)…"
  python3 -m venv .venv || { echo "Could not create the Python environment."; read -r _; exit 1; }
  .venv/bin/python -m pip install --upgrade pip >/dev/null
  .venv/bin/python -m pip install -r requirements.txt || { echo "Dependency install failed."; read -r _; exit 1; }
  .venv/bin/python -m playwright install chromium >/dev/null
  echo "Worker installed."
  echo
fi

# --- One-time: website dependencies ------------------------------------------
if [ ! -d node_modules ]; then
  echo "First-time setup: installing the dashboard…"
  npm install || { echo "Dashboard install failed."; read -r _; exit 1; }
  echo "Dashboard installed."
  echo
fi

# --- One-time: LinkedIn credentials ------------------------------------------
if [ ! -f .env ]; then
  echo "Let's connect your LinkedIn account (stored only on this computer)."
  read -r -p "  Your LinkedIn email: " LI_EMAIL
  read -r -s -p "  Your LinkedIn password: " LI_PASS
  echo
  cat > .env <<EOF
LINKEDIN_EMAIL=$LI_EMAIL
LINKEDIN_PASSWORD=$LI_PASS
COOKIES_PATH=cookies.json
DB_PATH=scheduler.db
MAX_INVITES_PER_RUN=5
WORKER_HEADLESS=false
OUTREACH_SPREADSHEET_PATH=outreach_spreadsheet.csv
OUTREACH_REACHED_OUT_BY=Saksham
OUTREACH_SEND_CHANNEL=invite
INMAIL_SUBJECT_TEMPLATE=Quick question for {{company}}
EOF
  echo "Saved."
  echo
fi

# --- Start the dashboard and open it -----------------------------------------
echo "Starting the dashboard… a browser tab will open in a few seconds."
echo "Keep this Terminal window open while you use the app."
echo

# Open the browser once the server answers.
( for _ in $(seq 1 40); do
    if curl -s -o /dev/null http://localhost:3000; then open "http://localhost:3000"; break; fi
    sleep 1
  done ) &

npm run dev
