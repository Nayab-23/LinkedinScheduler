# LinkedIn Outreach Console — Simple Guide

This tool finds the right people at companies you choose and sends them a
LinkedIn connection invite with your personal note. It runs on **your own Mac** —
there's no website to visit.

---

## One-time setup (about 10 minutes)

You only do this once. If you're not comfortable with steps 1–2, ask a
tech-savvy friend to do them — they take a couple of minutes.

1. **Install Google Chrome** (if you don't have it): https://www.google.com/chrome
2. **Install two free helpers** (the app needs them to run):
   - Node.js: https://nodejs.org → click the big **LTS** button, open the file, click through.
   - Python: https://www.python.org/downloads → click the yellow **Download** button, open the file, click through.
3. **Start the app**: open the project folder and **double-click `start-outreach.command`**.
   - The first time, a black Terminal window opens and installs everything
     (a few minutes) and asks for your **LinkedIn email and password** — type them
     and press Return. They're saved only on your computer.
   - When it's ready, your browser opens the dashboard automatically.

> If double-clicking shows a security warning, right-click the file → **Open** →
> **Open**. You only need to do that once.

---

## Every time you want to use it

1. **Double-click `start-outreach.command`.** Wait a few seconds — the dashboard
   opens in your browser. **Leave the black Terminal window open** while you work.
2. In the dashboard, click **Connect** (top-left area). A Chrome window opens on
   LinkedIn. Log in / approve any code it texts you. It closes itself when done,
   and the status turns to **Connected**.
3. **Add your companies**: paste company names in the "Add companies" box (one per
   line) and click **Add companies**.
4. Choose **Connection invite** or **Premium message**, then click **Discover**.
   A Chrome window opens, finds matching people, and closes.
   They appear in the **Prospect Review** list.
5. **Approve** the people you want (green ✓ on each row, or **Approve all**).
6. Click **Send approved**. It sends each person a connection invite with your
   note, pausing 20–45 seconds between them.
   - Every successful send is saved to `outreach_spreadsheet.csv` with company,
     person, and `Saksham` as the sender.
7. When you're finished, close the black Terminal window to shut it down.

---

## Important — please read

- **This uses your real LinkedIn account.** Sending too many invites too fast can
  get an account restricted. Keep it small: a handful at a time, not hundreds.
  The tool is deliberately slow and capped for this reason.
- **It's your account's activity.** Only reach out to people you'd genuinely want
  to connect with.
- If **Discover** finds no one for a company, that company just may not have
  matching Bay Area leaders — try another one.
- If a button seems stuck, close the browser tab and the Terminal window, then
  double-click `start-outreach.command` again.

---

## Editing your note

In the dashboard, the **Invite Message** box is your note. Keep it under 300
characters (LinkedIn's limit). Use `{{company}}` and it's swapped in for each
company automatically.
