#!/usr/bin/env python3
"""Internal link integrity for a built static site.

The build fails on broken imports. It does not fail on an href that points at a page
which was never generated. This check reads the built directory and the redirect file
and reports links with no target.

It reads href and src attributes, absolute and relative. It does not read srcset, CSS or
links that scripts build, does not honour <base>, and does not check that a #fragment
exists. Anything under /api/ is taken to be a function and skipped.

Usage:
    python3 bin/check_links.py --dist dist --redirects vercel.json
    python3 bin/check_links.py --dist dist --warn-only
    python3 bin/check_links.py --selftest
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import tempfile
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

SKIP_PREFIXES = ("/api/",)
# The path-to-regexp subset vercel.json uses: /:name, /:name*, /:name(regex) and (regex).
PARAM = re.compile(r"(/?):[A-Za-z_]\w*(\([^)]*\))?([*+?]?)|(\([^)]*\))")


def walk(directory: Path) -> list[Path]:
    return sorted(p for p in directory.rglob("*") if p.is_file())


def served_paths(dist: Path) -> set[str]:
    """Every URL path the built directory answers, with and without .html."""
    served: set[str] = set()
    for path in walk(dist):
        rel = "/" + path.relative_to(dist).as_posix()
        served.add(rel)
        if rel.endswith("/index.html"):
            base = rel[: -len("index.html")]
            served.update({base, base.rstrip("/") or "/"})
        elif rel.endswith(".html"):
            served.add(rel[: -len(".html")])
    return served


def source_pattern(source: str) -> re.Pattern[str]:
    """Turn a vercel.json redirect source into a regular expression."""
    parts, end = [], 0
    for match in PARAM.finditer(source):
        slash, regex, repeat, bare = match.groups()
        parts.append(re.escape(source[end:match.start()]))
        one = bare or regex or "[^/]+"
        if repeat in ("*", "+"):
            one = ".*" if repeat == "*" else ".+"
        optional = repeat in ("*", "?")
        parts.append(f"(?:{slash}{one})" + ("?" if optional else ""))
        end = match.end()
    parts.append(re.escape(source[end:]))
    return re.compile("^" + "".join(parts) + "$")


def redirects_in(path: Path | None) -> list[tuple[str, str, re.Pattern[str]]]:
    """(source, destination, pattern) for each redirect in a vercel.json style file."""
    if path is None:
        return []
    entries = json.loads(path.read_text(encoding="utf-8")).get("redirects", [])
    return [(e["source"], e["destination"], source_pattern(e["source"])) for e in entries]


class Links(HTMLParser):
    """Collects href and src, however they are quoted. Skips comments and script bodies."""

    def __init__(self) -> None:
        super().__init__()
        self.found: list[tuple[int, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        for name, value in attrs:
            if name in ("href", "src") and value:
                self.found.append((self.getpos()[0], value.strip()))


def links_in(path: Path) -> list[tuple[int, str]]:
    parser = Links()
    parser.feed(path.read_text(encoding="utf-8", errors="replace"))
    parser.close()
    return parser.found


def internal_path(target: str, page: str) -> str | None:
    """The path a link asks this site for, or None when it leaves the site or the page."""
    parts = urlsplit(target)
    if parts.scheme or parts.netloc or not parts.path:
        return None
    clean = unquote(urlsplit(urljoin(page, target)).path)
    return None if clean.startswith(SKIP_PREFIXES) else clean


def scan(dist: Path, redirects: Path | None) -> tuple[list[str], list[str]]:
    served = served_paths(dist)
    rules = redirects_in(redirects)
    dead: list[str] = []
    hops: list[str] = []

    def resolves(path: str) -> bool:
        return path in served or any(pattern.match(path) for _, _, pattern in rules)

    for page in [p for p in walk(dist) if p.suffix == ".html"]:
        rel = page.relative_to(dist).as_posix()
        for number, target in links_in(page):
            clean = internal_path(target, "/" + rel)
            if clean is None or resolves(clean):
                continue
            if clean.endswith("/") and clean.rstrip("/") in served:
                hops.append(f"{rel}:{number} -> {target} (extra redirect)")
                continue
            dead.append(f"{rel}:{number} -> {target}")

    for source, destination, _ in rules:
        clean = None if PARAM.search(urlsplit(destination).path) else internal_path(destination, "/")
        if clean is not None and not resolves(clean):
            dead.append(f"redirect {source} -> {destination}")

    return dead, hops


def report(dist: Path, redirects: Path | None, warn_only: bool) -> int:
    if not dist.is_dir():
        print(f"no build directory at {dist}", file=sys.stderr)
        return 2

    pages = len([p for p in walk(dist) if p.suffix == ".html"])
    if not pages:
        print(f"no .html files in {dist}, so nothing was checked", file=sys.stderr)
        return 2

    dead, hops = scan(dist, redirects)
    for line in dead:
        print(f"dead link    {line}")
    for line in hops:
        print(f"redirect hop {line}")

    print(f"\n{pages} pages, {len(dead)} dead links, {len(hops)} needless redirects")
    if warn_only:
        return 0
    return 1 if dead or hops else 0


def selftest() -> int:
    """Plant one defect at a time in a copy of the fixture and check the exit code."""
    source = Path(__file__).resolve().parent.parent / "tests" / "fixture"
    failures = 0

    def case(name: str, expected: int, body: str = "", redirect: dict | None = None,
             pages: tuple[str, ...] = ("missing.html",), empty: bool = False) -> None:
        nonlocal failures
        with tempfile.TemporaryDirectory() as raw:
            dist = Path(raw) / "dist"
            rules = json.loads((source / "redirects.json").read_text())
            if empty:
                dist.mkdir()
            else:
                shutil.copytree(source / "dist", dist)
                for page in pages:
                    (dist / page).parent.mkdir(exist_ok=True)
                    (dist / page).write_text("<!doctype html><title>Now it exists</title>")
                index = dist / "index.html"
                index.write_text(index.read_text().replace("</body>", body + "</body>"))
            if redirect:
                rules["redirects"].append(redirect)
            file = Path(raw) / "redirects.json"
            file.write_text(json.dumps(rules))
            code = report(dist, file, warn_only=False)
        print(f"selftest {'ok  ' if code == expected else 'FAIL'} {name}: exit {code}\n")
        failures += code != expected

    case("fixture with a dead link", 1, pages=())
    case("same fixture with the page added", 0)
    case("needless trailing slash", 1, '<a href="/about/">x</a>')
    case("dead link in single quotes", 1, "<a href='/gone'>x</a>")
    case("dead link without quotes", 1, "<a href=/gone>x</a>")
    case("dead relative link", 1, '<a href="gone.html">x</a>')
    case("links that leave the site or the page", 0,
         '<a href="https://example.com/gone">x</a><a href="//example.com/gone">x</a>'
         '<a href="mailto:a@example.com">x</a><a href="#top">x</a><a href="/api/gone">x</a>')
    case("live links in every accepted form", 0,
         '<a href="about.html">x</a><a href="./about">x</a><a href="/index.html">x</a>'
         '<a href="/about?a=1#b">x</a><a href="/docs/">x</a><a href="/two%20words">x</a>'
         '<!-- <a href="/gone">x</a> -->',
         pages=("missing.html", "docs/index.html", "two words.html"))
    case("wildcard redirect", 0, '<a href="/blog/2024/post">x</a>',
         {"source": "/blog/:path*", "destination": "/about"})
    case("wildcard redirect does not cover its neighbour", 1, '<a href="/blogs">x</a>',
         {"source": "/blog/:path*", "destination": "/about"})
    case("redirect to a page that does not exist", 1, "",
         {"source": "/gone", "destination": "/also-gone"})
    case("empty build directory", 2, empty=True)

    print("selftest ok" if not failures else f"selftest FAILED, {failures} cases")
    return 1 if failures else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist", type=Path, default=Path("dist"))
    parser.add_argument("--redirects", type=Path, default=Path("vercel.json"))
    parser.add_argument("--warn-only", action="store_true")
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args()

    if args.selftest:
        return selftest()
    redirects = args.redirects if args.redirects.exists() else None
    if redirects is None:
        print(f"no redirect file at {args.redirects}, checking without redirects", file=sys.stderr)
    return report(args.dist, redirects, args.warn_only)


if __name__ == "__main__":
    sys.exit(main())
