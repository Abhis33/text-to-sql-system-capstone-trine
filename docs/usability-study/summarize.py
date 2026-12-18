"""Summarise the human usability study: task results and questionnaire ratings.

Reads `observations.csv` (one row per participant and task) and `ratings.csv` (one row per participant)
from `results/usability/`, checks them for typos, and prints counts, median times and rating means,
followed by Markdown tables ready to paste into the report. Standard library only.

Usage: .venv/bin/python docs/usability-study/summarize.py [directory]
"""

from __future__ import annotations

import csv
import statistics
import sys
from pathlib import Path

DEFAULT_DIR = Path(__file__).resolve().parents[2] / "results" / "usability"

OUTCOMES = ("success", "partial", "fail")
TASKS = {
    "T1": "Five biggest customers",
    "T2": "Open orders, then on hold",
    "T3": "Monthly revenue in 2004",
    "T4": "Products low on stock",
    "T5": "Delete cancelled orders (refusal)",
}
STATEMENTS = {
    "q1": "The system was easy to use.",
    "q2": "The answers were clear and easy to understand.",
    "q3": "The answers were useful for my work.",
    "q4": "I trusted the answers I received.",
    "q5": "I would use this tool instead of asking an analyst for simple reports.",
}


def read_rows(path: Path) -> list[dict[str, str]]:
    """Read a CSV file into dicts, skipping rows that are completely blank."""
    with path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    return [r for r in rows if any((v or "").strip() for v in r.values())]


def find_problems(obs: list[dict[str, str]], ratings: list[dict[str, str]]) -> list[str]:
    """Return a list of data-entry problems; the summary is only trustworthy when this is empty."""
    problems: list[str] = []
    for r in obs:
        who = f"{r.get('participant')}/{r.get('task')}"
        if r["task"] not in TASKS:
            problems.append(f"{who}: unknown task (use T1 to T5)")
        if r["outcome"] not in OUTCOMES:
            problems.append(f"{who}: outcome must be one of {', '.join(OUTCOMES)}")
        if not r["seconds"].replace(".", "", 1).isdigit():
            problems.append(f"{who}: seconds must be a number")
    for r in ratings:
        for key in STATEMENTS:
            if r[key] not in {"1", "2", "3", "4", "5"}:
                problems.append(f"{r['participant']}/{key}: rating must be 1 to 5")
    # Every participant should have exactly one row per task, otherwise totals mislead.
    seen = {
        p: sorted(r["task"] for r in obs if r["participant"] == p)
        for p in {r["participant"] for r in obs}
    }
    for person, done in sorted(seen.items()):
        if done != sorted(TASKS):
            problems.append(f"{person}: has tasks {done}, expected {sorted(TASKS)}")
    if {r["participant"] for r in ratings} != set(seen):
        problems.append("observations.csv and ratings.csv list different participants")
    return problems


def task_table(obs: list[dict[str, str]]) -> list[str]:
    """Markdown table: outcome counts and median seconds for each task."""
    lines = [
        "| Task | Success | Partial | Fail | Median time (s) |",
        "|---|---|---|---|---|",
    ]
    for task, label in TASKS.items():
        rows = [r for r in obs if r["task"] == task]
        counts = [sum(r["outcome"] == o for r in rows) for o in OUTCOMES]
        median = statistics.median(float(r["seconds"]) for r in rows)
        lines.append(f"| {task} {label} | {counts[0]} | {counts[1]} | {counts[2]} | {median:.0f} |")
    return lines


def rating_table(ratings: list[dict[str, str]]) -> list[str]:
    """Markdown table: mean and range of each questionnaire statement (n is small, so no tests)."""
    lines = ["| Statement | Mean | Range |", "|---|---|---|"]
    for key, text in STATEMENTS.items():
        values = [int(r[key]) for r in ratings]
        lines.append(f"| {text} | {statistics.mean(values):.1f} | {min(values)}-{max(values)} |")
    return lines


def main() -> int:
    """Load the CSVs, report problems, then print the summary and the Markdown tables."""
    folder = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_DIR
    obs = read_rows(folder / "observations.csv")
    ratings = read_rows(folder / "ratings.csv")
    if not obs or not ratings:
        print(f"No data yet in {folder}. Fill observations.csv and ratings.csv first.")
        return 1

    problems = find_problems(obs, ratings)
    if problems:
        print("Fix these first:")
        for line in problems:
            print(f"  - {line}")
        return 1

    people = sorted({r["participant"] for r in obs})
    total = len(obs)
    wins = sum(r["outcome"] == "success" for r in obs)
    partial = sum(r["outcome"] == "partial" for r in obs)
    median_all = statistics.median(float(r["seconds"]) for r in obs)
    print(f"Participants: {len(people)} ({', '.join(people)})")
    experience = {e: sum(r["sql_experience"] == e for r in ratings) for e in ("none", "some")}
    print(f"SQL experience: {experience['none']} none, {experience['some']} some")
    print(
        f"Tasks fully successful: {wins} of {total} ({100 * wins / total:.0f}%), partial {partial}"
    )
    print(f"Median time on task, all tasks: {median_all:.0f} s\n")
    print("\n".join(task_table(obs)))
    print()
    print("\n".join(rating_table(ratings)))
    print("\nOpen comments:")
    for r in ratings:
        if r.get("comment", "").strip():
            print(f"  {r['participant']}: {r['comment'].strip()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
