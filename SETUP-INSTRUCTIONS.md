# Jira Report Toolkit — Setup Instructions

This guide explains **where to put your Personal Access Token (PAT)**, whether you need to do it every time, and how to run a report.

---

## Do I need to add my PAT every time?

**No — only once** (unless your token expires or is revoked).

After you save your PAT in the `.env` file, the `./run` script loads it automatically every time you run a report. You do **not** need to paste it again for each export.

You would only update it if:

- Jira gives you a **new** PAT
- Your old PAT **expired**
- You get a **401 Unauthorized** error when running `./run`

---

## Where exactly to add your PAT

### File location

Put your PAT in this file:

```
Cursor Projects/jira-report-toolkit/.env
```

Full path on your Mac:

```
/Users/rjacobs/Desktop/Cursor Projects/jira-report-toolkit/.env
```

**Not** in `jira_export.py`, **not** in the README, and **not** in `.env.example`.

---

## One-time setup (step by step)

### Step 1 — Create the `.env` file (if it does not exist)

Open **Terminal** and run:

```bash
cd "/Users/rjacobs/Desktop/Cursor Projects/jira-report-toolkit"
cp .env.example .env
```

### Step 2 — Get your PAT from Jira

1. Log into Jira in your browser.
2. Click your **profile picture** (top right) → **Profile**.
3. Open **Personal Access Tokens** (sometimes under **Security**).
4. Click **Create token**.
5. Name it something like `jira-report-export`.
6. **Copy the token immediately** — Jira usually shows it only once.

### Step 3 — Paste your PAT into `.env`

Open the `.env` file in Cursor:

1. Press **Cmd + P**
2. Type `.env`
3. Open `jira-report-toolkit/.env`

The file should look like this:

```env
JIRA_TOKEN=paste-your-real-pat-here
JIRA_URL=https://service.getwellnetwork.com
```

**Replace** `paste-your-real-pat-here` with the token you copied from Jira.

**Rules:**

- Paste the token **directly after** `JIRA_TOKEN=` with **no spaces**
- Do **not** use quotes unless your token contains special characters (usually quotes are not needed)
- Leave `JIRA_URL` as your company Jira URL (the same host you use in the browser)
- Save the file (**Cmd + S**)

**Example** (fake token shown):

```env
JIRA_TOKEN=MzI0MTE5ODk2MDI3OexampleTokenStringHere
JIRA_URL=https://service.getwellnetwork.com
```

### Step 4 — Use Unix line endings (Mac)

In Cursor, look at the **bottom-right** of the editor while `.env` is open.

- If it says **CRLF**, click it and change to **LF**
- Save again

This prevents the error: `Unknown file attribute c`

### Step 5 — Make the run script executable (once)

```bash
cd "/Users/rjacobs/Desktop/Cursor Projects/jira-report-toolkit"
chmod +x run
```

---

## Running a report (every time after setup)

You only need to edit your query file — not your PAT.

```bash
cd "/Users/rjacobs/Desktop/Cursor Projects/jira-report-toolkit"
./run leadership my-report
```

Your query file lives in `new queries/my-report.queries`. See **`new queries/HOW-TO-RUN-A-NEW-REPORT.txt`** for creating a new file.

### Where outputs go

After the run finishes, open:

```
jira-report-toolkit/outputs/leadership-<period>/
```

| File | What it is |
|------|------------|
| `leadership-dashboard.html` | Interactive dashboard for leadership |
| `leadership-report.docx` | Editable Word report |
| `sources/` | Cached CSV data per query |

Open the dashboard:

```bash
open outputs/leadership-*/leadership-dashboard.html
```

---

## Quick reference

| Question | Answer |
|----------|--------|
| Where does the PAT go? | `jira-report-toolkit/.env` → line `JIRA_TOKEN=...` |
| Do I enter it every run? | **No** — only once in `.env` |
| What do I edit each period? | Your `.queries` file in `new queries/` |
| What files do I share with leadership? | `leadership-dashboard.html` and `leadership-report.docx` |

---

## Security reminders

- **Never** share your PAT in email, Slack, or chat.
- **Never** commit `.env` to Git — it is listed in `.gitignore` on purpose.
- **Revoke** the PAT in Jira when you are done with a one-time project (Profile → Personal Access Tokens → Revoke).

---

## Troubleshooting

| Problem | Fix |
|---------|-----|
| `Missing JIRA_TOKEN` | Run from the `jira-report-toolkit` folder so `.env` is loaded |
| `Unknown file attribute c` | Set `.env` and `run` to **LF** line endings (see Step 4) |
| `401 Unauthorized` | PAT is wrong or expired — create a new one and update `.env` |
| `403 Forbidden` | PAT works but API access is blocked — ask your Jira admin |
| `436` or connection error | Connect to VPN; verify `JIRA_URL` matches your browser Jira URL |

---

## Need help?

If a run fails, copy the **error message** from Terminal (not your PAT) and share it for troubleshooting.
