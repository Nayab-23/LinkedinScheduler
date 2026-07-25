# LinkedInScheduler Project Plan

## Goal
Build a user-facing outreach product for a consultant/recruiting workflow:

- Target companies and people in the Bay Area
- Focus on leadership roles
- Focus on functions like Marketing, GTM/Go-to-Market, Growth, Revenue, PR,
  Communications, HR, Business Tech, and university partnerships
- Use LinkedIn connection invites with a custom note
- Provide a smooth UI/UX that someone else can use from Vercel

## Product Shape
The app is currently structured as:

- A Next.js frontend for campaign setup and review
- A Python Playwright worker for LinkedIn login, discovery, and invite sending
- A SQLite-backed queue/history layer for prospects and messages

## Current UX Intent
The frontend should behave like a campaign console:

- Add target companies
- Configure filters for role, location, and business area
- Connect LinkedIn once to save a browser session
- Discover prospects from the worker
- Review and approve prospects before sending
- Send invites with a daily cap

The UI should feel like a real product, not a demo shell.

## Data/Targeting Model
The intended targeting rules are:

- Companies: the customer supplies a list, not synthetic examples
- Location: Bay Area and nearby locations
- Seniority: Manager, Senior Manager, Director, VP
- Functions: Marketing, GTM/Go-to-Market, Growth, Revenue, PR,
  Communications, HR, Business Tech
- Partnerships: especially university-related roles

## Important Constraint
This is browser automation, not an official LinkedIn API integration.

The current approach depends on:

- Logging into LinkedIn in a browser
- Persisting cookies/session state
- Using Playwright to navigate LinkedIn pages
- Scraping/searching with selectors that may break if LinkedIn changes its UI

## Problems We Hit

### 1. `python-dotenv` crash
The first blocker was:

```text
ModuleNotFoundError: No module named 'dotenv'
```

Cause:

- Python entrypoints imported `load_dotenv()`
- The runtime did not always have `python-dotenv` installed

Fix applied:

- Added `env_loader.py`
- Switched the Python entrypoints to use a local `.env` loader fallback

### 2. Missing `.env` values
The next failure was:

```text
KeyError: 'LINKEDIN_EMAIL'
```

Cause:

- `save_session.py` expected credentials in environment variables
- `.env` was missing or incomplete

Fix applied:

- Added explicit environment validation
- The app now returns a readable error if required env vars are missing

Required env vars:

- `LINKEDIN_EMAIL`
- `LINKEDIN_PASSWORD`
- `COOKIES_PATH`
- `DB_PATH`

### 3. Frontend 404 confusion
The user saw a 404 in the browser.

Cause:

- Another project was already running on `localhost:3000`
- This repo was served on a different port

Fix/workflow:

- Run the project from this repo directory
- Open the port printed by `npm run dev`
- For this repo it has been using `http://localhost:3001` or `http://localhost:3004` depending on conflicts

### 4. Connect button looked like it did nothing
Cause:

- The login flow was completing in the worker, but the result was not surfaced clearly
- The worker could also hang if LinkedIn landed on a different post-login screen than expected

Fixes applied:

- The API route now streams worker stdout/stderr into the Next terminal
- Login flow now waits more flexibly for LinkedIn feed/login completion

## Current Architecture

### Frontend
Files:

- `app/page.tsx`
- `app/layout.tsx`
- `app/globals.css`

Role:

- Campaign setup
- Target company entry
- Filter controls
- Review queue
- Sending controls
- Activity log

### API routes
Files:

- `app/api/connect-linkedin/route.ts`
- `app/api/discover/route.ts`

Role:

- Start LinkedIn session capture
- Start prospect discovery
- Proxy the work to the Python worker

### Python worker
Files:

- `linkedin.py`
- `save_session.py`
- `main.py`
- `outreach.py`
- `add_message.py`
- `db.py`
- `env_loader.py`

Role:

- Browser automation
- Cookie/session handling
- Search/discovery
- Message/invite sending
- Queue persistence

### Runtime helper
File:

- `scripts/run-python.mjs`

Role:

- Pick the available Python interpreter
- Run the worker from the Next API routes

## What Has Been Verified

- `npm run build` passes
- `python3 -m py_compile linkedin.py` passes
- The Next app renders correctly on the correct port
- The root route exists and is not a 404 when the right server is running

## Remaining Risks

- LinkedIn UI selectors may change
- Login may fail due to 2FA, CAPTCHA, or account checkpointing
- The automation depends on browser behavior that can be flaky
- The current worker approach is better suited for local/self-hosted execution than Vercel serverless

## Next Steps

### Product

- Connect the prospect discovery flow to real company input
- Replace any leftover demo assumptions with real campaign state
- Keep the UI focused on fast campaign setup and review

### Reliability

- Improve worker logs for login, discovery, and sending
- Add clearer error states in the frontend
- Capture worker failures in the activity feed

### Deployment

- Keep frontend deployable to Vercel
- Run browser automation outside Vercel serverless functions
- Use a separate worker/runtime for LinkedIn actions

## How To Restart Cleanly

From the repo root:

```bash
pkill -f "/Users/nayab/Downloads/Hackathons/LinkedinScheduler.*next dev"
npm run dev
```

Then open the port printed in the terminal.

## Notes For Future Work

- Do not reintroduce synthetic company/person demo data unless it is clearly labeled
- Keep the environment variable contract explicit
- Keep the connection/login flow visible and logged
- Prefer practical, low-friction UX over extra screens
