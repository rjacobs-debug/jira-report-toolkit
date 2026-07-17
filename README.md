# Jira Leadership Report Toolkit

Build leadership-ready reports from multiple Jira JQL queries.

**Outputs:** interactive HTML dashboard + Word (DOCX) document.

## Quick start

```bash
cd jira-report-toolkit
cp .env.example .env          # add your JIRA_TOKEN
./run leadership --init my-report
# edit new queries/my-report.queries
./run leadership my-report
open outputs/leadership-*/leadership-dashboard.html
```

## Documentation

| File | Purpose |
|------|---------|
| [START-HERE.txt](START-HERE.txt) | First-time orientation |
| [new queries/HOW-TO-RUN-A-NEW-REPORT.txt](new%20queries/HOW-TO-RUN-A-NEW-REPORT.txt) | Create and run a new report |
| [RUN-GUIDE.md](RUN-GUIDE.md) | Repeat use each period |
| [QUICK-RUN.txt](QUICK-RUN.txt) | One-page reference |
| [SETUP-INSTRUCTIONS.md](SETUP-INSTRUCTIONS.md) | Jira PAT setup |
| [JIRA-API-SETUP.md](JIRA-API-SETUP.md) | API / token details |

## Folder layout

```
jira-report-toolkit/
├── new queries/          ← your .queries files live here
├── data/                 ← bed list and shared reference data
├── outputs/              ← generated reports (gitignored)
├── jira_report/          ← Python package
├── run                   ← entry point
├── requirements.txt      ← Python dependencies
└── .env                  ← your Jira token (not committed)
```

## Commands

| Command | What it does |
|---------|----------------|
| `./run leadership --init NAME` | Create `new queries/NAME.queries` |
| `./run leadership NAME` | Fetch Jira data and build report |
| `./run leadership` | Interactive wizard |
| `./run leadership --rebuild-html DIR` | Regenerate HTML from cached CSVs |

## Setup

1. Copy `.env.example` to `.env` and set `JIRA_TOKEN`
2. First run creates a local `.venv` and installs [requirements.txt](requirements.txt)
3. See [SETUP-INSTRUCTIONS.md](SETUP-INSTRUCTIONS.md) for PAT creation

Never commit `.env`.
