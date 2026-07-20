# Leadership `--with-data` Implementation Plan

> **For agentic workers:** Implement tasks in order. One command: `./run leadership my-report --with-data`.

**Goal:** One leadership command loads a `.queries` file (Jira JQL) and auto-attaches the newest `data/query_*.csv` or `data/queue_*.csv` (facility counts). Optional `--csv PATH` overrides auto-pick.

**Files:**
- `jira_report/data_csv.py` (new) — discover/classify CSVs
- `jira_report/cli.py` — `--with-data`, `--csv`
- `jira_report/leadership_input.py` — `analyze_as` / role for CSV kinds
- `jira_report/generate_dashboard.py` — use facility CSV for bed/facility counts
- `run` — do not skip JIRA_TOKEN for leadership `--csv` / `--with-data`
- Docs: `QUICK-RUN.txt`, `new queries/HOW-TO-RUN-A-NEW-REPORT.txt`

## Task 1: Helper module
## Task 2: CLI + run script
## Task 3: Dashboard facility CSV wiring
## Task 4: Docs + verify `--help`
