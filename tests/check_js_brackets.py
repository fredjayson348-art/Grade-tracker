"""Crude bracket-balance check for the front-end modules.

Not a parser: it strips comments, strings and template literals, then verifies
that every bracket closes in order. Catches gross syntax damage (the common
failure mode when hand-editing JS) without needing a JS toolchain.
"""

from __future__ import annotations

import sys
from pathlib import Path

PAIRS = {")": "(", "]": "[", "}": "{"}
OPENERS = set(PAIRS.values())


def strip(source: str) -> str:
    out: list[str] = []
    index = 0
    length = len(source)
    while index < length:
        char = source[index]
        nxt = source[index + 1] if index + 1 < length else ""

        if char == "/" and nxt == "/":
            index = source.find("\n", index)
            if index == -1:
                break
            continue
        if char == "/" and nxt == "*":
            end = source.find("*/", index + 2)
            index = length if end == -1 else end + 2
            continue
        if char in "\"'`":
            quote = char
            index += 1
            while index < length:
                if source[index] == "\\":
                    index += 2
                    continue
                if source[index] == quote:
                    index += 1
                    break
                index += 1
            continue
        out.append(char)
        index += 1
    return "".join(out)


def check(path: Path) -> list[str]:
    problems: list[str] = []
    stack: list[tuple[str, int]] = []
    for line_number, line in enumerate(strip(path.read_text(encoding="utf-8")).splitlines(), start=1):
        for column, char in enumerate(line, start=1):
            if char in OPENERS:
                stack.append((char, line_number))
            elif char in PAIRS:
                if not stack:
                    problems.append(f"{path.name}:{line_number}: stray '{char}'")
                elif stack[-1][0] != PAIRS[char]:
                    opener, opened_at = stack[-1]
                    problems.append(
                        f"{path.name}:{line_number}: '{char}' closes '{opener}' opened at line {opened_at}"
                    )
                    stack.pop()
                else:
                    stack.pop()
    for opener, line_number in stack:
        problems.append(f"{path.name}:{line_number}: '{opener}' is never closed")
    return problems


def main() -> int:
    roots = [Path("static/js"), Path("templates")]
    files = sorted(path for root in roots for path in root.rglob("*") if path.is_file())
    failures = 0
    for path in files:
        if path.suffix not in {".js", ".html"}:
            continue
        for problem in check(path):
            print(problem)
            failures += 1
    print(f"checked {len(files)} files, {failures} problem(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
