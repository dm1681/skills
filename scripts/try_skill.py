#!/usr/bin/env python3
"""Does Claude Code pick a skill by itself for a request that should need it?

    python scripts/try_skill.py <skill> "<request>" ["<request>" ...] [--runs 3]

Write each request the way its user would type it, without the skill's name. The
script starts a fresh `claude -p` per run, in the current folder, with only the
tools that read and load skills, so a run cannot change anything. It stops at
the first skill loaded. Exits 1 when any request picks the skill in fewer than
half of its runs. Runs count against the Claude plan's usage.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

TOOLS = "Skill,Read,Glob,Grep"


def loaded_skill(line: str) -> str | None:
    """The skill a stream-json line loads, through the tool or by reading its file."""
    try:
        event = json.loads(line)
    except ValueError:
        return None
    if not isinstance(event, dict) or event.get("type") != "assistant":
        return None
    for block in (event.get("message") or {}).get("content") or []:
        if not isinstance(block, dict) or block.get("type") != "tool_use":
            continue
        args = block.get("input") or {}
        if block.get("name") == "Skill":
            return str(args.get("skill", "")).lstrip("/")
        parts = str(args.get("file_path", "")).replace("\\", "/").split("/")
        if block.get("name") == "Read" and parts[-1] == "SKILL.md" and len(parts) > 1:
            return parts[-2]
    return None


def matches(picked: str | None, skill: str) -> bool:
    """`plugin:skill` and `skill` name the same skill."""
    return bool(picked) and picked.split(":")[-1] == skill.split(":")[-1]


def run_once(claude: str, request: str, model: str | None, timeout: int) -> str:
    """The skill loaded, or `none`, or `error: ...`."""
    command = [claude, "-p", "--output-format", "stream-json", "--verbose",
               "--no-session-persistence", "--strict-mcp-config", "--tools", TOOLS]
    if model:
        command += ["--model", model]
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
    timed_out = threading.Event()
    timer = threading.Timer(timeout, lambda: (timed_out.set(), process.kill()))
    timer.start()
    last = ""
    try:
        process.stdin.write(request)
        process.stdin.close()
        for line in process.stdout:
            last = line.strip() or last
            picked = loaded_skill(line)
            if picked:
                return picked
        if timed_out.is_set():
            return f"error: no skill and no answer in {timeout} s"
        return "none" if process.wait() == 0 else f"error: {last[:200]}"
    finally:
        timer.cancel()
        process.kill()
        process.wait()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("skill")
    parser.add_argument("requests", nargs="+", metavar="request")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--model", help="default: the model a new session uses")
    parser.add_argument("--timeout", type=int, default=90, help="seconds per run")
    args = parser.parse_args(argv)
    claude = shutil.which("claude")
    if not claude:
        print("The `claude` command is not on PATH.", file=sys.stderr)
        return 2
    jobs = [(request, run) for request in args.requests for run in range(args.runs)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda job: run_once(claude, job[0], args.model, args.timeout), jobs))
    weak = False
    for index, request in enumerate(args.requests):
        got = results[index * args.runs:(index + 1) * args.runs]
        hits = sum(matches(picked, args.skill) for picked in got)
        weak |= hits * 2 < args.runs
        print(f"{hits}/{args.runs} picked {args.skill}: {request}")
        for other in sorted({p for p in got if not matches(p, args.skill)}):
            print(f"      instead: {other}")
    if weak:
        print("Weak: name this request's situation in the skill's description, reinstall and run again.")
    return 1 if weak else 0


if __name__ == "__main__":
    sys.exit(main())
