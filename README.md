# Jira Leadership Report Toolkit

Build leadership-ready reports from multiple Jira JQL queries.

**Outputs:** interactive HTML dashboard + Word document.

## Quick start

```bash
cd "/Users/rjacobs/Desktop/Cursor Projects/jira-report-toolkit"
cp .env.example .env          # add JIRA_TOKEN
./run leadership --init my-report
# edit new queries/my-report.queries
./run leadership my-report
open outputs/leadership-*/leadership-dashboard.html
```

## Documentation

| File | Purpose |
|------|---------|
| `START-HERE.txt` | First-time orientation |
| `new queries/HOW-TO-RUN-A-NEW-REPORT.txt` | Create and run a new report |
| `RUN-GUIDE.md` | Repeat use each period |
| `QUICK-RUN.txt` | One-page reference |
| `SETUP-INSTRUCTIONS.md` | Jira PAT setup |

## Folder layout

```
jira-report-toolkit/
├── new queries/          ← your .queries files live here
├── outputs/              ← generated reports
├── jira_report/          ← Python package (do not edit)
├── run                   ← entry point
└── .env                  ← your Jira token (not committed)
```

## Commands

| Command | What it does |
|---------|----------------|
| `./run leadership --init NAME` | Create `new queries/NAME.queries` |
| `./run leadership NAME` | Fetch Jira data and build report |
| `./run leadership` | Interactive wizard |
| `./run leadership --rebuild-html DIR` | Regenerate HTML from cached CSVs |
