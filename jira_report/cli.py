"""Command-line interface for the Jira report toolkit."""

from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime
from pathlib import Path

from jira_report import __version__
from jira_report.config import (
    DEFAULT_JIRA_URL,
    DEFAULT_OUTPUT_DIR,
    QUERIES_DIR,
    QueryProfile,
    list_queries,
    load_query,
    resolve_output_dir,
    save_query,
)
from jira_report.data_csv import (
    classify_csv_kind,
    facility_csv_display_name,
    find_latest_data_csv,
    resolve_data_csv_path,
)
from jira_report.leadership_input import (
    LEADERSHIP_DIR,
    LeadershipInput,
    QueryInput,
    find_leadership_queries_file,
    list_leadership_query_files,
    resolve_leadership_path,
    run_interactive_wizard,
    queries_file_stem,
)
from jira_report.queries_file import create_queries_template, load_leadership_input
from jira_report.brief_pipeline import run_brief_pipeline
from jira_report.brief_profile import is_brief_profile, list_briefs, load_brief
from jira_report.composite_pipeline import run_composite_pipeline
from jira_report.leadership_pipeline import run_leadership_pipeline
from jira_report.pipeline import build_report_from_csv, run_full_pipeline
from jira_report.report_profile import REPORTS_DIR, list_reports, load_report

SUBCOMMANDS = {
    "list", "export", "report", "new-query", "run", "build", "reports",
    "brief", "briefs", "leadership",
}

SAVED_SLUG_RE = re.compile(r"^[a-zA-Z0-9][-a-zA-Z0-9._]*$")
JQL_HINT_RE = re.compile(
    r"(=|!=|~|>=|<=|>|<|\bIN\b|\bAND\b|\bOR\b|\bORDER\s+BY\b|"
    r"\bproject\b|\bstatus\b|\bissuetype\b|\bcreated\b|\bresolved\b)",
    re.IGNORECASE,
)


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug or "report"


def auto_slug() -> str:
    return datetime.now().strftime("report-%Y%m%d-%H%M%S")


def auto_title() -> str:
    return f"Jira Issue Report — {datetime.now().strftime('%B %d, %Y')}"


def profile_from_jql(jql: str, *, no_comments: bool = False, title: str = "") -> QueryProfile:
    slug = auto_slug()
    return QueryProfile(
        name=title or auto_title(),
        slug=slug,
        title=title or auto_title(),
        jql=jql.strip(),
        jira_url=DEFAULT_JIRA_URL,
        include_comments=not no_comments,
    )


def looks_like_saved_slug(text: str) -> bool:
    return bool(SAVED_SLUG_RE.match(text.strip()))


def looks_like_jql(text: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return False
    if " " in stripped:
        return True
    return bool(JQL_HINT_RE.search(stripped))


def format_query_not_found_error(slug: str) -> str:
    leadership_files = list_leadership_query_files()
    lines = [
        f"Query '{slug}' not found.",
        "",
        "Saved leadership reports live in new queries/*.queries and run with:",
        f"  ./run leadership {slug}",
    ]

    target = slug.strip().lower()
    close = [
        p for p in leadership_files
        if target in queries_file_stem(p) or queries_file_stem(p) in target
    ]
    if close:
        lines.append("")
        lines.append("Did you mean:")
        for path in close[:5]:
            stem = Path(path.name.strip()).stem
            lines.append(f"  ./run leadership {stem}")

    if leadership_files:
        lines.append("")
        lines.append("Available leadership query files:")
        for path in leadership_files:
            lines.append(f"  {Path(path.name.strip()).stem}")

    lines.extend([
        "",
        "For raw JQL, quote the query:",
        "  ./run 'project = MSO AND status = Open'",
    ])
    return "\n".join(lines)


def extract_jql_and_flags(argv: list[str]) -> tuple[str, list[str]]:
    if "--jql" in argv:
        idx = argv.index("--jql")
        if idx + 1 >= len(argv):
            raise SystemExit("Error: --jql requires a value")
        jql = argv[idx + 1]
        flags = argv[:idx] + argv[idx + 2 :]
        return jql, flags

    jql_parts: list[str] = []
    flags: list[str] = []
    for arg in argv:
        if arg.startswith("--") and jql_parts:
            flags = argv[len(jql_parts) :]
            break
        if arg.startswith("--") and not jql_parts:
            flags = argv
            break
        jql_parts.append(arg)

    jql = " ".join(jql_parts).strip()
    return jql, flags


def load_jql_from_file(path_str: str) -> str:
    path = Path(path_str).expanduser()
    if not path.is_absolute():
        candidates = [
            Path.cwd() / path,
            QUERIES_DIR / path,
            QUERIES_DIR / path.name,
        ]
        for candidate in candidates:
            if candidate.exists():
                path = candidate
                break
    if not path.exists():
        raise FileNotFoundError(f"JQL file not found: {path_str}")
    jql = path.read_text(encoding="utf-8").strip()
    if not jql:
        raise ValueError(f"JQL file is empty: {path}")
    return jql


def parse_simple_flags(flags: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--export-only", action="store_true")
    parser.add_argument("--no-comments", action="store_true")
    parser.add_argument("--title", default="")
    parser.add_argument("--formats", default="md,docx")
    parser.add_argument("--output", "-o", default="")
    parser.add_argument("--jql-file", default="")
    return parser.parse_args(flags)


def print_simple_usage() -> None:
    print(
        "Jira Report Toolkit\n"
        "\n"
        "Usage:\n"
        "  ./run 'your JQL query here'\n"
        "  ./run --jql-file queries/my-query.jql\n"
        "  ./run queries/my-query.jql\n"
        "\n"
        "Use a .jql file when your query contains apostrophes (e.g. St. Joseph's).\n"
        "\n"
        "Example:\n"
        "  ./run 'project = MSO AND status = Open ORDER BY created DESC'\n"
        "\n"
        "Setup (once):\n"
        "  cp .env.example .env    # add JIRA_TOKEN\n"
        "\n"
        "Optional:\n"
        "  ./run 'JQL...' --export-only     # CSV only, no Word report\n"
        "  ./run 'JQL...' --no-comments     # faster export\n"
        "  ./run list                       # saved query profiles\n"
        "  ./run build <report-slug>        # multi-source combined report\n"
        "  ./run brief <brief-slug>         # BiWeekly Support Brief (DOCX)\n"
        "  ./run reports                    # list combined report profiles\n"
        "  ./run briefs                     # list support brief profiles\n"
        "  ./run leadership                 # interactive wizard\n"
        "  ./run leadership my-report       # from new queries/my-report.queries\n"
        "  ./run leadership my-report --with-data  # also auto-attach newest data/query_*.csv\n"
        "  ./run leadership --init my-report  # create a new .queries file\n"
    )


def cmd_reports(_: argparse.Namespace) -> int:
    profiles = list_reports()
    if not profiles:
        print("No report profiles. Copy reports/_template.json to reports/my-report.json")
        return 0
    print(f"{'SLUG':<28} {'NAME'}")
    print("-" * 70)
    for profile in profiles:
        source_count = len(profile.sources)
        print(f"{profile.slug:<28} {profile.name} ({source_count} sources)")
    return 0


def cmd_briefs(_: argparse.Namespace) -> int:
    profiles = list_briefs()
    if not profiles:
        print("No brief profiles. Copy reports/_brief-template.json to reports/my-brief.json")
        return 0
    print(f"{'SLUG':<32} {'PERIOD':<22} {'NAME'}")
    print("-" * 80)
    for profile in profiles:
        print(f"{profile.slug:<32} {profile.period_display():<22} {profile.name}")
    return 0


def cmd_brief(args: argparse.Namespace) -> int:
    profile = load_brief(args.brief)
    output_dir = Path(args.output) if args.output else profile.output_dir()

    run_brief_pipeline(
        profile,
        output_dir,
        skip_jira=args.offline,
    )

    print(f"\nDone.")
    print(f"  {output_dir.resolve()}/")
    print(f"  support-brief.docx")
    return 0


def _append_data_csv_sources(inp: LeadershipInput, args: argparse.Namespace) -> int:
    """Attach --csv / --with-data sources to the leadership input. Returns exit code."""
    csv_paths: list[Path] = []
    explicit = list(getattr(args, "csv", None) or [])
    for raw in explicit:
        try:
            csv_paths.append(resolve_data_csv_path(raw))
        except FileNotFoundError as exc:
            print(str(exc), file=sys.stderr)
            return 1

    if getattr(args, "with_data", False):
        if explicit:
            print("Note: --csv overrides --with-data auto-pick; using explicit path(s).")
        else:
            latest = find_latest_data_csv()
            if latest is None:
                print(
                    "Error: --with-data set but no data/query_*.csv or data/queue_*.csv found.\n"
                    "Place a CSV in data/ or pass --csv path/to/file.csv",
                    file=sys.stderr,
                )
                return 1
            csv_paths.append(latest)

    seen: set[str] = set()
    for path in csv_paths:
        key = str(path.resolve())
        if key in seen:
            continue
        seen.add(key)
        kind = classify_csv_kind(path)
        if kind == "jira":
            analyze_as, role = "jira", "metric"
            name = path.stem
        elif kind == "facility":
            analyze_as, role = "", "facility_counts"
            name = facility_csv_display_name(path)
        else:
            analyze_as, role = "", "data"
            name = path.stem
            print(
                f"Warning: {path.name} is not a Jira ticket CSV or facility-count CSV; "
                f"it will be copied into the output but not analyzed as tickets."
            )
        inp.queries.append(
            QueryInput(
                name=name,
                source_type="csv",
                path=str(path),
                analyze_as=analyze_as,
                role=role,
            )
        )
        print(f"Attached data CSV ({kind}): {path}")
    return 0


def cmd_leadership(args: argparse.Namespace) -> int:
    if args.rebuild_html:
        from jira_report.generate_dashboard import rebuild_dashboard_from_output
        out = resolve_output_dir(args.rebuild_html)
        path = rebuild_dashboard_from_output(out)
        print(f"Rebuilt dashboard: {path}")
        return 0
    source_file: Path | None = None

    if args.init:
        slug = slugify(args.init)
        out_path = LEADERSHIP_DIR / f"{slug}.queries"
        try:
            create_queries_template(out_path)
        except FileExistsError:
            print(f"File already exists: {out_path}", file=sys.stderr)
            print(f"Edit it, then run: ./run leadership {out_path.name}")
            return 1
        print(f"Created: {out_path}")
        print(f"\nNext steps:")
        print(f"  1. Open and edit: new queries/{out_path.name}")
        print(f"  2. See: new queries/HOW-TO-RUN-A-NEW-REPORT.txt")
        print(f"  3. Run: ./run leadership {out_path.stem}")
        print(f"     Or with data CSV: ./run leadership {out_path.stem} --with-data")
        return 0

    query_path = args.queries_file or args.file

    if args.interactive:
        inp = run_interactive_wizard()
    elif query_path:
        source_file = resolve_leadership_path(query_path)
        inp = load_leadership_input(source_file)
    elif args.queries:
        names = args.names or []
        jqls = args.queries or []
        if len(names) != len(jqls):
            print("Error: provide matching --name and --jql pairs", file=sys.stderr)
            return 1
        queries = [QueryInput(name=n, jql=j) for n, j in zip(names, jqls)]
        inp = LeadershipInput(
            title=args.title or "Leadership Support Report",
            period_label=args.period or "",
            queries=queries,
        )
    else:
        inp = run_interactive_wizard()

    if _append_data_csv_sources(inp, args) != 0:
        return 1

    output_dir = Path(args.output) if args.output else None
    run_leadership_pipeline(
        inp,
        output_dir,
        skip_jira=args.offline,
        source_file=source_file,
    )
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    profile = load_report(args.report)
    output_dir = Path(args.output) if args.output else profile.output_dir()
    formats = set(args.formats.split(","))

    run_composite_pipeline(
        profile,
        output_dir,
        formats=formats,
        skip_jira=args.offline,
    )

    print(f"\nDone.")
    print(f"  {output_dir.resolve()}/")
    print(f"  summary.docx")
    return 0


def cmd_list(_: argparse.Namespace) -> int:
    profiles = list_queries()
    if not profiles:
        print("No saved queries in queries/")
        return 0
    print(f"{'SLUG':<24} {'NAME'}")
    print("-" * 60)
    for profile in profiles:
        print(f"{profile.slug:<24} {profile.name}")
    return 0


def run_with_profile(
    profile: QueryProfile,
    *,
    export_only: bool = False,
    formats: set[str] | None = None,
    output_dir: Path | None = None,
) -> Path:
    out = output_dir or profile.output_dir()

    if export_only:
        from jira_report.export import export_issues

        print(f"\n=== Exporting ===")
        print(f"JQL: {profile.jql}\n")
        export_issues(
            jql=profile.jql,
            output_dir=out,
            jira_url=profile.jira_url,
            include_comments=profile.include_comments,
            query_name=profile.name,
        )
    else:
        print(f"\n=== JQL ===")
        print(profile.jql)
        run_full_pipeline(profile, out, formats=formats or {"md", "docx"})

    return out


def cmd_default(argv: list[str]) -> int:
    if not argv:
        print_simple_usage()
        return 1

    if len(argv) == 1 and not argv[0].startswith("-"):
        slug = argv[0]
        if slug.endswith(".queries") or slug.endswith(".query"):
            argv = ["leadership", slug]
        else:
            leadership_file = find_leadership_queries_file(slug)
            if leadership_file is not None:
                argv = ["leadership", Path(leadership_file.name.strip()).stem]
            else:
                report_path = REPORTS_DIR / f"{slug}.json"
                query_path = QUERIES_DIR / f"{slug}.json"
                if report_path.exists() and is_brief_profile(report_path):
                    argv = ["brief", slug]
                elif report_path.exists():
                    argv = ["build", slug]
                elif query_path.exists():
                    argv = ["run", slug]
                elif looks_like_saved_slug(slug) and not looks_like_jql(slug):
                    print(format_query_not_found_error(slug), file=sys.stderr)
                    return 1

    if argv[0] in SUBCOMMANDS:
        parser = build_advanced_parser()
        args = parser.parse_args(argv)
        return args.func(args)

    # JQL from file avoids shell quoting issues (apostrophes in hospital names, etc.)
    if argv[0] == "--jql-file":
        if len(argv) < 2:
            print("Error: --jql-file requires a path", file=sys.stderr)
            return 1
        try:
            jql = load_jql_from_file(argv[1])
        except (FileNotFoundError, ValueError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        flags = argv[2:]
    elif len(argv) >= 1 and argv[0].endswith(".jql"):
        try:
            jql = load_jql_from_file(argv[0])
        except (FileNotFoundError, ValueError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        flags = argv[1:]
    else:
        try:
            jql, flags = extract_jql_and_flags(argv)
        except SystemExit as exc:
            print(exc, file=sys.stderr)
            return 1

    options = parse_simple_flags(flags)
    if options.jql_file:
        try:
            jql = load_jql_from_file(options.jql_file)
        except (FileNotFoundError, ValueError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1

    if not jql:
        print("Error: enter a JQL query in quotes.", file=sys.stderr)
        print_simple_usage()
        return 1

    profile = profile_from_jql(jql, no_comments=options.no_comments, title=options.title)
    out = Path(options.output) if options.output else None
    formats = set(options.formats.split(","))

    result_dir = run_with_profile(
        profile,
        export_only=options.export_only,
        formats=formats,
        output_dir=out,
    )

    print(f"\nDone.")
    print(f"  {result_dir.resolve()}/")
    print(f"  issues.csv")
    if not options.export_only:
        print(f"  summary.docx")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    if args.query:
        profile = load_query(args.query)
    elif args.jql:
        profile = profile_from_jql(
            args.jql,
            no_comments=args.no_comments,
            title=args.title if args.title != "Jira Issue Summary" else "",
        )
    else:
        print("Error: provide a saved query name or --jql", file=sys.stderr)
        return 1

    output_dir = Path(args.output) if args.output else profile.output_dir(
        Path(args.output_root) if args.output_root else None
    )
    formats = set(args.formats.split(","))

    run_full_pipeline(
        profile,
        output_dir,
        formats=formats,
        skip_export=args.csv is not None,
        csv_path=Path(args.csv) if args.csv else None,
    )
    print(f"\nDone. Outputs in: {output_dir.resolve()}")
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    if args.query:
        profile = load_query(args.query)
    elif args.jql:
        profile = profile_from_jql(args.jql, no_comments=args.no_comments)
    else:
        print("Error: provide a saved query slug or --jql", file=sys.stderr)
        return 1

    output_dir = Path(args.output) if args.output else profile.output_dir()
    from jira_report.export import export_issues

    export_issues(
        jql=profile.jql,
        output_dir=output_dir,
        jira_url=profile.jira_url,
        include_comments=profile.include_comments,
        query_name=profile.name,
    )
    print(f"\nExported to: {output_dir.resolve()}")
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    csv_path = Path(args.csv)
    if not csv_path.exists():
        print(f"Error: CSV not found: {csv_path}", file=sys.stderr)
        return 1

    slug = args.slug or auto_slug()
    output_dir = Path(args.output) if args.output else DEFAULT_OUTPUT_DIR / slug
    formats = set(args.formats.split(","))

    build_report_from_csv(
        csv_path,
        output_dir,
        title=args.title or auto_title(),
        account_label=args.account or "",
        jql=args.jql or "",
        formats=formats,
    )
    print(f"\nDone. Outputs in: {output_dir.resolve()}")
    return 0


def cmd_new_query(args: argparse.Namespace) -> int:
    slug = args.slug or slugify(args.name)
    profile = QueryProfile(
        name=args.name,
        slug=slug,
        title=args.title or f"{args.name} — Issue Summary",
        jql=args.jql,
        account_label=args.account or "",
        description=args.description or "",
        jira_url=args.url or DEFAULT_JIRA_URL,
        include_comments=not args.no_comments,
    )
    path = save_query(profile)
    print(f"Created query profile: {path}")
    print(f"Run with: ./run {slug}")
    return 0


def build_advanced_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="jira-report",
        description="Export Jira issues and generate leadership summaries (MD, PDF, DOCX).",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")

    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="List saved query profiles")
    p_list.set_defaults(func=cmd_list)

    p_run = sub.add_parser("run", help="Full pipeline: export + analyze + publish")
    p_run.add_argument("query", nargs="?", help="Saved query slug (from queries/*.json)")
    p_run.add_argument("--jql", help="Ad-hoc JQL (instead of saved query)")
    p_run.add_argument("--title", default="Jira Issue Summary", help="Report title")
    p_run.add_argument("--account", help="Account label shown in report header")
    p_run.add_argument("--slug", help="Output folder name for ad-hoc runs")
    p_run.add_argument("--url", default=DEFAULT_JIRA_URL, help="Jira base URL")
    p_run.add_argument("--output", "-o", help="Output directory")
    p_run.add_argument("--output-root", help="Root folder for outputs (default: outputs/)")
    p_run.add_argument("--csv", help="Skip export; analyze this CSV instead")
    p_run.add_argument("--formats", default="md,docx", help="Comma-separated: md,pdf,docx")
    p_run.add_argument("--no-comments", action="store_true", help="Skip fetching comments")
    p_run.set_defaults(func=cmd_run)

    p_export = sub.add_parser("export", help="Export issues only (CSV + JSON, no report)")
    p_export.add_argument("query", nargs="?", help="Saved query slug")
    p_export.add_argument("--jql", help="Ad-hoc JQL (instead of saved query)")
    p_export.add_argument("--title", help="Label for export metadata")
    p_export.add_argument("--slug", help="Output folder name for ad-hoc export")
    p_export.add_argument("--url", default=DEFAULT_JIRA_URL, help="Jira base URL")
    p_export.add_argument("--output", "-o", help="Output directory")
    p_export.add_argument("--no-comments", action="store_true")
    p_export.set_defaults(func=cmd_export)

    p_report = sub.add_parser("report", help="Generate report from existing CSV")
    p_report.add_argument("csv", help="Path to issues CSV")
    p_report.add_argument("--title", default="")
    p_report.add_argument("--account", help="Account label for report header")
    p_report.add_argument("--jql", help="JQL string for report footer")
    p_report.add_argument("--slug", help="Output folder name under outputs/")
    p_report.add_argument("--output", "-o", help="Output directory")
    p_report.add_argument("--formats", default="md,docx")
    p_report.set_defaults(func=cmd_report)

    p_new = sub.add_parser("new-query", help="Create a new saved query profile")
    p_new.add_argument("--name", required=True, help="Display name for the query")
    p_new.add_argument("--jql", required=True, help="JQL query string")
    p_new.add_argument("--slug", help="Filename slug (auto-generated from name if omitted)")
    p_new.add_argument("--title", help="Report title")
    p_new.add_argument("--account", help="Account label")
    p_new.add_argument("--description", default="")
    p_new.add_argument("--url", default=DEFAULT_JIRA_URL)
    p_new.add_argument("--no-comments", action="store_true")
    p_new.set_defaults(func=cmd_new_query)

    p_reports = sub.add_parser("reports", help="List multi-source report profiles")
    p_reports.set_defaults(func=cmd_reports)

    p_build = sub.add_parser("build", help="Build a multi-source combined report")
    p_build.add_argument("report", help="Report profile slug (from reports/*.json)")
    p_build.add_argument("--output", "-o", help="Output directory")
    p_build.add_argument("--formats", default="md,docx", help="Comma-separated: md,pdf,docx")
    p_build.add_argument(
        "--offline",
        action="store_true",
        help="Skip live Jira exports (use csv/markdown sources only)",
    )
    p_build.set_defaults(func=cmd_build)

    p_briefs = sub.add_parser("briefs", help="List BiWeekly Support Brief profiles")
    p_briefs.set_defaults(func=cmd_briefs)

    p_brief = sub.add_parser("brief", help="Build a BiWeekly Support Brief (DOCX)")
    p_brief.add_argument("brief", help="Brief profile slug (from reports/*.json)")
    p_brief.add_argument("--output", "-o", help="Output directory")
    p_brief.add_argument(
        "--offline",
        action="store_true",
        help="Skip live Jira exports (use cached csv sources only)",
    )
    p_brief.set_defaults(func=cmd_brief)

    p_leadership = sub.add_parser(
        "leadership",
        help="Build leadership report + interactive dashboard from JQL queries",
    )
    p_leadership.add_argument(
        "queries_file",
        nargs="?",
        help="Plain-text .queries file (recommended) or .json file",
    )
    p_leadership.add_argument(
        "--file", "-f",
        help="Same as positional queries_file",
    )
    p_leadership.add_argument(
        "--init",
        metavar="NAME",
        help="Create new queries/NAME.queries from template",
    )
    p_leadership.add_argument(
        "--interactive", "-i",
        action="store_true",
        help="Interactive wizard to enter JQL queries",
    )
    p_leadership.add_argument("--title", help="Report title")
    p_leadership.add_argument("--period", help="Period label (e.g. 04.24.26 - 05.07.26)")
    p_leadership.add_argument(
        "--name", action="append", dest="names",
        help="Query name (repeat with --jql for each query)",
    )
    p_leadership.add_argument(
        "--jql", action="append", dest="queries",
        help="JQL query (repeat with --name for each query)",
    )
    p_leadership.add_argument("--output", "-o", help="Output directory")
    p_leadership.add_argument(
        "--offline",
        action="store_true",
        help="Skip live Jira exports (use cached CSV sources only)",
    )
    p_leadership.add_argument(
        "--with-data",
        action="store_true",
        help="Also attach the newest data/query_*.csv or data/queue_*.csv (facility counts)",
    )
    p_leadership.add_argument(
        "--csv",
        action="append",
        default=[],
        metavar="PATH",
        help="Attach a CSV from data/ (or absolute path); may be repeated. Overrides --with-data auto-pick",
    )
    p_leadership.add_argument(
        "--rebuild-html",
        metavar="OUTPUT_DIR",
        help="Regenerate dashboard HTML from cached sources (no Jira calls)",
    )
    p_leadership.set_defaults(func=cmd_leadership)

    return parser


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]

    if not argv or argv[0] in {"-h", "--help"}:
        print_simple_usage()
        return 0 if argv and argv[0] in {"-h", "--help"} else 1

    if argv[0] == "--version":
        print(f"jira-report {__version__}")
        return 0

    return cmd_default(argv)
