# Leadership Report — Run Guide

Use this every reporting period after your first setup.

## 1. Go to the toolkit

```bash
cd "/Users/rjacobs/Desktop/Cursor Projects/jira-report-toolkit"
```

## 2. Edit your query file

Open your file in `new queries/` — for example `new queries/my-report.queries`.

Update:

- `period:` line (display label for the report)
- Date ranges in each JQL block (`created >=` / `created <=`)

Section format:

```
--- Phone Calls ---
project = MSO AND created >= "2026-06-15" AND created <= "2026-06-28"
```

## 3. Run

```bash
./run leadership my-report
```

## 4. Open outputs

```bash
open outputs/leadership-*/leadership-dashboard.html
open outputs/leadership-*/leadership-report.docx
```

## Starting a brand-new report

```bash
./run leadership --init client-ytd
```

Edit `new queries/client-ytd.queries`, then run `./run leadership client-ytd`.

See **`new queries/HOW-TO-RUN-A-NEW-REPORT.txt`** for the full walkthrough.

## Rebuild dashboard without Jira

```bash
./run leadership --rebuild-html leadership-06-15-25-06-15-26
```

## Troubleshooting

| Problem | Fix |
|---------|-----|
| Missing JIRA_TOKEN | Add PAT to `.env` (see SETUP-INSTRUCTIONS.md) |
| `---` in JQL error | Fix section header: `--- Name ---` |
| 401 Unauthorized | Renew PAT in Jira, update `.env` |
| Path not found | Quote the full `cd` path (spaces in folder names) |
