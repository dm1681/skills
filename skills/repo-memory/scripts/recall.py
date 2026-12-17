"""Find short, source-linked passages in a checkout's tracked Markdown."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("terms", nargs="+", help="literal text, matched case-insensitively")
    parser.add_argument("--path", action="append", help="repository-relative Markdown file or directory")
    parser.add_argument("--limit", type=int, default=8, help="maximum lines to return (1-30)")
    args = parser.parse_args()
    if not 1 <= args.limit <= 30:
        parser.error("--limit must be between 1 and 30")
    if any(not s.strip() or len(s) > 160 or "\n" in s or "\r" in s for s in args.terms):
        parser.error("each search term must be a single nonempty line of up to 160 characters")

    paths = [":(glob)*.md", ":(glob)docs/**/*.md"]
    if args.path:
        paths = []
        for name in args.path:
            parts = name.replace("\\", "/").rstrip("/").split("/")
            if any(p in ("", ".", "..") or any(c in p for c in ":*?[]") for p in parts):
                parser.error("use a literal relative path within this checkout")
            path = "/".join(parts)
            paths.append(":(glob)" + (path if path.endswith(".md") else path + "/**/*.md"))

    root = subprocess.check_output(["git", "rev-parse", "--show-toplevel"], encoding="utf-8").rstrip("\n")
    command = ["git", "--no-pager", "grep", "--no-color", "--no-textconv", "-I", "-i", "-F", "-n"]
    for term in args.terms:
        command.extend(["-e", term])
    # Git grep skips untracked files and symlinks. Limit what reaches the agent
    # even if a common term matches a long report or a generated table.
    with subprocess.Popen(command + ["--", *paths], cwd=Path(root), stdout=subprocess.PIPE) as proc:
        assert proc.stdout is not None
        count = 0
        for line in proc.stdout:
            if count < args.limit:
                text = line.decode("utf-8", "replace").rstrip()
                print(text if len(text) <= 480 else text[:477] + "...")
            count += 1
        status = proc.wait()
    if status == 1:
        print("No matching tracked Markdown lines in scope.")
    elif status:
        return status
    elif count > args.limit:
        print(f"{count - args.limit} more matching lines. Narrow the term or use --path.")
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        sys.exit(main())
    except (OSError, subprocess.CalledProcessError) as error:
        print(f"Cannot search the checkout: {error}", file=sys.stderr)
        sys.exit(2)
