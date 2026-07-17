# How to Set Up the Jira API to Pull Ticket Information

This guide explains how to connect to Get Well’s Jira Service Management instance and pull ticket data using the **Jira Report Toolkit** in this folder. You only need to complete the one-time API setup once; after that, you run queries whenever you need fresh data.

---

## What you are setting up

The toolkit talks to Jira’s **REST API** over HTTPS. It does not use your Jira password. Instead, it uses a **Personal Access Token (PAT)** that you create in Jira and store locally in a `.env` file.

When you run a report or export:

1. The toolkit reads `JIRA_TOKEN` and `JIRA_URL` from `.env`
2. It verifies the connection (`/rest/api/2/myself`)
3. It runs your **JQL** query (`/rest/api/2/search`)
4. It optionally pulls comments for each ticket
5. It saves results to **CSV** and **JSON** under `outputs/`

---

## Prerequisites

| Requirement | Notes |
|-------------|--------|
| **Jira account** | Same login you use at `https://service.getwellnetwork.com` |
| **VPN** | Required when working off-network (same as browser Jira) |
| **Python 3** | macOS includes `python3`; the `./run` script creates a virtual environment automatically |
| **Permissions** | Your account must be allowed to view the projects/tickets in your JQL |

---

## One-time setup (about 10 minutes)

### Step 1 — Open the toolkit folder

In Terminal:

```bash
cd "/Users/rjacobs/Desktop/Cursor Projects/jira-report-toolkit"
```

### Step 2 — Create your `.env` file

```bash
cp .env.example .env
```

This creates a local secrets file. **Never commit `.env` to Git** — it is already listed in `.gitignore`.

### Step 3 — Create a Personal Access Token in Jira

1. Log into Jira: `https://service.getwellnetwork.com`
2. Click your **profile picture** (top right) → **Profile**
3. Open **Personal Access Tokens** (may be under **Security**)
4. Click **Create token**
5. Name it something recognizable, e.g. `jira-report-export`
6. **Copy the token immediately** — Jira usually shows it only once

If you lose the token, revoke it and create a new one.

### Step 4 — Add the token and URL to `.env`

Open `.env` in Cursor (`Cmd + P` → type `.env`) and set:

```env
JIRA_TOKEN=paste-your-real-pat-here
JIRA_URL=https://service.getwellnetwork.com
```

Rules:

- Paste the token **directly after** `JIRA_TOKEN=` with **no spaces**
- Do **not** wrap the token in quotes unless it contains special characters
- `JIRA_URL` must match the host you use in the browser (no trailing path, no `/servicedesk/...`)

Example (fake token):

```env
JIRA_TOKEN=MzI0MTE5ODk2MDI3OexampleTokenStringHere
JIRA_URL=https://service.getwellnetwork.com
```

Save the file (`Cmd + S`).

### Step 5 — Use Unix line endings (Mac)

With `.env` open, check the bottom-right of the editor:

- If it says **CRLF**, click it and change to **LF**
- Save again

This avoids the error: `Unknown file attribute c`

### Step 6 — Make the run script executable (once)

```bash
chmod +x run
```

The first time you run `./run`, it will also create `.venv` and install Python dependencies (`requests`, etc.).

---

## Verify the API connection

Run a small export to confirm authentication works:

```bash
cd "/Users/rjacobs/Desktop/Cursor Projects/jira-report-toolkit"
./run export --jql 'project = MSO AND created >= -7d' --slug test-connection --no-comments
```

Expected output:

```
Connected as: Your Name
JQL: project = MSO AND created >= -7d
Fetched X / X
Wrote X issues to outputs/test-connection/
```

If you see **Connected as: …**, your API setup is working.

Results are written to:

```
outputs/test-connection/issues.csv
outputs/test-connection/issues.json
```

---

## How authentication works (for reference)

The toolkit sends your PAT as a **Bearer token** on every API request:

```http
GET https://service.getwellnetwork.com/rest/api/2/search?jql=...
Authorization: Bearer YOUR_PAT_HERE
Accept: application/json
```

Endpoints used:

| Endpoint | Purpose |
|----------|---------|
| `/rest/api/2/myself` | Verify token and show connected user |
| `/rest/api/2/search` | Run JQL and return ticket fields |
| `/rest/api/2/issue/{key}/comment` | Pull comments (when not using `--no-comments`) |

Ticket fields exported include: key, summary, description, status, priority, assignee, reporter, created, updated, resolved, labels, project, product custom field, and comments.

---

## Pulling tickets after setup

You do **not** need to re-enter your PAT each time. Edit your query, then run.

### Option A — Leadership report (multiple JQL blocks → dashboard + Word doc)

Create a query file:

```bash
./run leadership --init my-report
```

Edit `new queries/my-report.queries`, then run:

```bash
./run leadership my-report
```

See `new queries/HOW-TO-RUN-A-NEW-REPORT.txt` for query file format.

### Option B — Export only (CSV + JSON, no report)

Using ad-hoc JQL:

```bash
./run export --jql 'project = MSO AND created >= "2026-01-01"' --slug jan-tickets
```

Using a saved query slug from `queries/`:

```bash
./run export my-saved-query
```

Skip comments for faster runs:

```bash
./run export --jql 'project = MSO' --slug quick-export --no-comments
```

### Option C — One-line JQL from the shell

```bash
./run 'project = MSO AND status = Open' --export-only
```

**Tip:** For JQL with apostrophes (e.g. client names), put the query in a `.queries` file instead of typing it directly in Terminal.

---

## Where output files go

| Command | Output location |
|---------|-----------------|
| `./run export --slug foo` | `outputs/foo/issues.csv` and `issues.json` |
| `./run leadership my-report` | `outputs/leadership-<period>/` (dashboard, Word doc, cached sources) |

Each JSON export includes metadata:

```json
{
  "exported_at": "2026-06-24T...",
  "query_name": "...",
  "jql": "...",
  "issue_count": 42,
  "issues": [ ... ]
}
```

---

## Optional: test the API with curl

If you want to confirm the token outside the toolkit (replace `YOUR_PAT`):

```bash
curl -s \
  -H "Authorization: Bearer YOUR_PAT" \
  -H "Accept: application/json" \
  "https://service.getwellnetwork.com/rest/api/2/myself" | python3 -m json.tool
```

Search example:

```bash
curl -s \
  -H "Authorization: Bearer YOUR_PAT" \
  -H "Accept: application/json" \
  --get "https://service.getwellnetwork.com/rest/api/2/search" \
  --data-urlencode 'jql=project = MSO AND created >= -7d' \
  --data-urlencode 'maxResults=5' \
  --data-urlencode 'fields=summary,status,created' | python3 -m json.tool
```

Do not paste your real PAT into shared terminals, chat, or tickets.

---

## Troubleshooting

| Problem | Likely cause | Fix |
|---------|--------------|-----|
| `Missing JIRA_TOKEN` | `.env` missing or not loaded | Run from `jira-report-toolkit` folder; confirm `.env` exists |
| `Unknown file attribute c` | Windows (CRLF) line endings | Set `.env` and `run` to **LF** |
| `401 Unauthorized` / `Invalid or expired PAT` | Bad or expired token | Create a new PAT in Jira; update `.env` |
| `403 Forbidden` | Token valid but API blocked | Ask Jira admin to confirm API access for your account |
| Connection timeout / `436` | Off VPN or wrong URL | Connect to VPN; verify `JIRA_URL` matches browser |
| Zero tickets for a query | JQL returned no rows for that period | Expected for quiet accounts; report still generates. Confirm JQL in Jira’s issue search UI if unexpected |
| Shell errors with apostrophes | JQL typed in Terminal | Move JQL into a `.queries` file |

---

## Security reminders

- Store your PAT **only** in `.env` on your machine
- **Never** commit `.env`, paste tokens in Slack/email, or share Terminal output that includes the token
- Revoke unused tokens in Jira: Profile → Personal Access Tokens → Revoke
- Rotate the token if you suspect it was exposed

---

## Quick reference

| Question | Answer |
|----------|--------|
| Where does the PAT go? | `jira-report-toolkit/.env` → `JIRA_TOKEN=...` |
| What is the Jira URL? | `JIRA_URL=https://service.getwellnetwork.com` |
| Do I enter the PAT every run? | **No** — only once in `.env` |
| How do I pull tickets? | `./run export --jql '...'` or `./run leadership my-report` |
| Where are tickets saved? | `outputs/<slug>/issues.csv` and `issues.json` |
| Related guides | `SETUP-INSTRUCTIONS.md`, `RUN-GUIDE.md`, `new queries/HOW-TO-RUN-A-NEW-REPORT.txt` |

---

## Need help?

If a run fails, copy the **error message from Terminal** (not your PAT) and share it for troubleshooting.
