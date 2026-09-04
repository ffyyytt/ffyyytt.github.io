#!/usr/bin/env python3
"""Convert a Google Sites export folder to the ffyyytt.github.io repo layout.

Use the current cloned GitHub Pages repository as the authoritative base.  The
converter creates a new repository folder, keeps unselected content, and then
applies site-wide path repair and validation.  ZIP input remains supported for
compatibility, but the output is always a folder so it can be reviewed and
pushed with Git.

Typical full update:

    python parse.py PUBLISHED --repo ffyyytt.github.io --output ffyyytt.github.io-ready

Add ``--push`` to commit and push the generated repository after validation.
Use repeated ``--only PAGE`` options when importing only selected pages.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from contextlib import ExitStack
from datetime import datetime
import hashlib
import html
from html.parser import HTMLParser
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import tempfile
from urllib.parse import quote, unquote, urlsplit, urlunsplit
from zipfile import ZipFile


DEFAULT_GITHUB_URL = "https://ffyyytt.github.io/"
DEFAULT_GOOGLE_SITE = "https://sites.google.com/view/duonganhkiet"
DEFAULT_ANALYTICS_ID = "G-HEFX4ERE73"
CANONICAL_LOGO = "1dce35e1bacde929ba1ee2ccccd25ead.jpg"
OLD_LOGO = "8c6de6e4450b13a123ad2be007815dea.jpg"


# Google Sites exports all pages at the root.  These mappings reproduce the
# repository layout currently used by ffyyytt.github.io.
DEFAULT_PAGE_MAP = {
    "CV.html": "CV.html",
    "Artificial Intelligence.html": "Artificial Intelligence.html",
    "AI Papers.html": "Artificial Intelligence/AI Papers.html",
    "AI Competitions.html": "Artificial Intelligence/AI Competitions.html",
    "Others_1.html": "Artificial Intelligence/Others.html",
    "GLRec2021.html": "Artificial Intelligence/AI Competitions/GLRec2021.html",
    "GLRet2021.html": "Artificial Intelligence/AI Competitions/GLRet2021.html",
    "iBioHash2024.html": "Artificial Intelligence/AI Competitions/iBioHash2024.html",
    "Information Security.html": "Information Security.html",
    "IS Papers.html": "Information Security/IS Papers.html",
    "IS Competitions.html": "Information Security/IS Competitions/IS Competitions.html",
    "ECW2023.html": "Information Security/IS Competitions/ECW2023.html",
    "SECCOND CTF 2023.html": "Information Security/IS Competitions/SECCOND CTF 2023.html",
    "NSUCRYPTO2024 others.html": "Information Security/NSUCRYPTO2024 others.html",
    "Others.html": "Information Security/Others.html",
    "Mathematics.html": "Mathematics.html",
    "M Papers.html": "Math/Papers.html",
    "M Competitions.html": "Math/Competitions.html",
    "Projects.html": "Projects.html",
    "Blogs.html": "Blogs.html",
    "Brussels.html": "blog/Brussels/Brussels.html",
    "PhD rejection.html": "blog/PhD rejection.html",
    "TensorFlow vs PytTorch.html": "blog/TensorFlow vs PytTorch.html",
    "duong2024leveraging_1.html": "Publications/duong2024leveraging.html",
    "MSThesis.html": "Publications/MSThesis.html",
    "projectM1.html": "Publications/projectM1.html",
}

DEFAULT_DIRECTORY_MAP = {
    "CV": "CV",
    "Artificial Intelligence": "Artificial Intelligence",
    "AI Papers": "Artificial Intelligence/AI Papers",
    "AI Competitions": "Artificial Intelligence/AI Competitions",
    "Information Security": "Information Security",
    "IS Papers": "Information Security/IS Papers",
    "IS Competitions": "Information Security/IS Competitions",
    "Others": "Information Security/Others",
    "M Competitions": "Math",
    "Brussels": "blog/Brussels",
}

GOOGLE_PATH_ALIASES = {
    "": "CV.html",
    "cv": "CV.html",
    "artificial-intelligence": "Artificial Intelligence.html",
    "artificial-intelligence/ai-papers": "AI Papers.html",
    "artificial-intelligence/ai-competitions": "AI Competitions.html",
    "artificial-intelligence/others": "Others_1.html",
    "information-security": "Information Security.html",
    "information-security/is-papers": "IS Papers.html",
    "information-security/is-competitions": "IS Competitions.html",
    "information-security/others": "Others.html",
    "mathematics": "Mathematics.html",
    "mathematics/m-papers": "M Papers.html",
    "mathematics/m-competitions": "M Competitions.html",
    "projects": "Projects.html",
    "blogs": "Blogs.html",
}

PUBLICATION_RE = re.compile(r"^(?:duong|toofanee)\d{4}[a-z0-9_-]*\.html$", re.IGNORECASE)
NOINDEX_RE = re.compile(
    r"<meta\b(?=[^>]*\bname\s*=\s*(['\"])robots\1)"
    r"(?=[^>]*\bcontent\s*=\s*(['\"])[^'\"]*noindex[^'\"]*\2)[^>]*>\s*",
    re.IGNORECASE,
)
MIGRATION_GA_RE = re.compile(
    r"\s*<!-- BEGIN MIGRATION GOOGLE ANALYTICS -->.*?"
    r"<!-- END MIGRATION GOOGLE ANALYTICS -->\s*",
    re.DOTALL,
)
GA_URL_RE = re.compile(
    r"(googletagmanager\.com/gtag/js\?id=)G-[A-Z0-9]+", re.IGNORECASE
)
GA_CONFIG_RE = re.compile(
    r"(gtag\(\s*['\"]config['\"]\s*,\s*['\"])G-[A-Z0-9]+(['\"])",
    re.IGNORECASE,
)
NAV_PATCH_RE = re.compile(
    r"\s*<!-- BEGIN GITHUB PAGES NAVIGATION FIX -->.*?"
    r"<!-- END GITHUB PAGES NAVIGATION FIX -->\s*",
    re.DOTALL,
)
HIDDEN_NAV_RE = re.compile(
    r"\s*<style\s+id=['\"]page-navigation-disabled['\"][^>]*>.*?</style>\s*",
    re.IGNORECASE | re.DOTALL,
)
SEARCH_RE = re.compile(
    r"<a\b[^>]*class=['\"][^'\"]*github-site-search[^'\"]*['\"][^>]*>.*?</a>",
    re.IGNORECASE | re.DOTALL,
)
HEADER_RE = re.compile(
    r"<header\b(?=[^>]*\bid\s*=\s*(['\"])atIdViewHeader\1)[^>]*>.*?</header>",
    re.IGNORECASE | re.DOTALL,
)
DESKTOP_NAV_RE = re.compile(
    r"<nav\b[^>]*class=['\"][^'\"]*\bplFg0c\b[^'\"]*['\"][^>]*>.*?</nav>",
    re.IGNORECASE | re.DOTALL,
)
URL_ATTR_RE = re.compile(
    r"(?P<prefix>\b(?:href|src|poster|action|data-url|data-src)\s*=\s*)"
    r"(?P<quote>['\"])(?P<url>.*?)(?P=quote)",
    re.IGNORECASE,
)
TITLE_RE = re.compile(r"<title\b[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
H1_RE = re.compile(r"<h1\b[^>]*>(.*?)</h1>", re.IGNORECASE | re.DOTALL)
TAG_RE = re.compile(r"<[^>]+>")


class _NoopParser(HTMLParser):
    """Force stdlib's HTML parser to scan a page during validation."""


def fail(message: str) -> "NoReturn":
    raise SystemExit(f"Error: {message}")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def safe_extract(archive: Path, destination: Path) -> None:
    with ZipFile(archive) as zf:
        for info in zf.infolist():
            member = PurePosixPath(info.filename)
            mode = info.external_attr >> 16
            if member.is_absolute() or ".." in member.parts or stat.S_ISLNK(mode):
                fail(f"unsafe ZIP member: {info.filename!r}")
        zf.extractall(destination)


def content_root(path: Path, stack: ExitStack, label: str) -> Path:
    if path.is_dir():
        return path.resolve()
    if not path.is_file() or path.suffix.casefold() != ".zip":
        fail(f"{label} must be a directory or ZIP file: {path}")
    temporary = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="sites-convert-")))
    safe_extract(path, temporary)
    children = [item for item in temporary.iterdir() if item.name != "__MACOSX"]
    if len(children) == 1 and children[0].is_dir():
        return children[0]
    return temporary


def parse_mapping(value: str) -> tuple[str, str]:
    if "=" not in value:
        raise argparse.ArgumentTypeError("mapping must be SOURCE=DESTINATION")
    source, destination = (part.strip().replace("\\", "/") for part in value.split("=", 1))
    if not source or not destination or ".." in PurePosixPath(destination).parts:
        raise argparse.ArgumentTypeError("mapping contains an unsafe or empty path")
    return source, destination


def is_publication_name(name: str) -> bool:
    return bool(PUBLICATION_RE.fullmatch(name)) or name in {"MSThesis.html", "projectM1.html"}


def infer_page_map(source: Path, custom: list[tuple[str, str]]) -> dict[str, Path]:
    mapping = {name: Path(destination) for name, destination in DEFAULT_PAGE_MAP.items()}
    for page in source.glob("*.html"):
        if page.name.startswith("google"):
            continue
        if page.name not in mapping:
            mapping[page.name] = Path("Publications") / page.name if is_publication_name(page.name) else Path(page.name)
    for source_name, destination in custom:
        if not source_name.casefold().endswith(".html"):
            fail(f"page mapping source must be an HTML filename: {source_name}")
        mapping[source_name] = Path(destination)
    return mapping


def infer_directory_map(
    source: Path,
    page_map: dict[str, Path],
    custom: list[tuple[str, str]],
) -> dict[str, Path]:
    mapping = {name: Path(destination) for name, destination in DEFAULT_DIRECTORY_MAP.items()}
    for directory in source.iterdir():
        if not directory.is_dir() or directory.name == "__MACOSX":
            continue
        page_name = directory.name + ".html"
        if directory.name not in mapping and page_name in page_map:
            target_page = page_map[page_name]
            mapping[directory.name] = target_page.parent / directory.name
        elif directory.name not in mapping:
            mapping[directory.name] = Path(directory.name)
    for source_name, destination in custom:
        mapping[source_name] = Path(destination)
    return mapping


def normalized_selector(value: str) -> str:
    value = unquote(value).strip().replace("\\", "/")
    return value[:-5].casefold() if value.casefold().endswith(".html") else value.casefold()


def select_pages(
    source: Path,
    page_map: dict[str, Path],
    selectors: list[str],
) -> list[Path]:
    pages = [page for page in source.glob("*.html") if not page.name.startswith("google")]
    if selectors:
        wanted = {normalized_selector(value) for value in selectors}
        selected = []
        matched: set[str] = set()
        for page in pages:
            target = page_map.get(page.name, Path(page.name))
            choices = {
                page.name.casefold(),
                page.stem.casefold(),
                target.as_posix().casefold(),
                target.stem.casefold(),
            }
            for selector in wanted:
                if selector in choices or selector + ".html" in choices:
                    selected.append(page)
                    matched.add(selector)
        missing = wanted - matched
        if missing:
            fail("--only did not match: " + ", ".join(sorted(missing)))
        pages = selected

    # The export can contain a legacy *_1 alias for the same destination.  Use
    # the canonical filename when both are present, while retaining the alias in
    # page_map so old links are still repaired.
    by_destination: dict[Path, list[Path]] = defaultdict(list)
    for page in pages:
        by_destination[page_map[page.name]].append(page)
    result = []
    for destination, candidates in by_destination.items():
        result.append(
            min(
                candidates,
                key=lambda item: ("_1" in item.stem, item.name != destination.name, len(item.name), item.name),
            )
        )
    return sorted(result, key=lambda item: item.name.casefold())


def copy_tree_merge(source: Path, destination: Path) -> int:
    copied = 0
    for path in sorted(source.rglob("*")):
        if not path.is_file():
            continue
        target = destination / path.relative_to(source)
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists() or sha256(path) != sha256(target):
            shutil.copy2(path, target)
            copied += 1
    return copied


def referenced_source_directories(page: Path, source: Path) -> set[str]:
    result: set[str] = set()
    data = page.read_text(encoding="utf-8", errors="replace")
    for match in URL_ATTR_RE.finditer(data):
        value = html.unescape(match.group("url")).strip()
        split = urlsplit(value)
        if split.scheme or split.netloc or not split.path or split.path.startswith("/"):
            continue
        decoded = unquote(split.path).replace("\\", "/")
        first = PurePosixPath(decoded).parts[0] if PurePosixPath(decoded).parts else ""
        if first and (source / first).is_dir():
            result.add(first)
    if (source / page.stem).is_dir():
        result.add(page.stem)
    return result


def text_content(fragment: str) -> str:
    return " ".join(html.unescape(TAG_RE.sub(" ", fragment)).split())


def slugify(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", unquote(value).casefold()).strip("-")


def page_signature(path: Path) -> tuple[str, str]:
    data = path.read_text(encoding="utf-8", errors="replace")
    title = TITLE_RE.search(data)
    h1 = H1_RE.search(data)
    return (
        text_content(title.group(1)) if title else "",
        text_content(h1.group(1)) if h1 else "",
    )


def build_google_slug_map(source: Path, page_map: dict[str, Path]) -> dict[str, Path]:
    result: dict[str, Path] = {}
    ambiguous: set[str] = set()

    def add(key: str, target: Path) -> None:
        key = key.strip("/").casefold()
        if not key or key in ambiguous:
            return
        if key in result and result[key] != target:
            result.pop(key, None)
            ambiguous.add(key)
        else:
            result[key] = target

    for google_path, source_name in GOOGLE_PATH_ALIASES.items():
        if source_name in page_map:
            result[google_path] = page_map[source_name]
    for source_name, target in page_map.items():
        add(slugify(Path(source_name).stem), target)
        target_without_suffix = target.with_suffix("")
        add("/".join(slugify(part) for part in target_without_suffix.parts), target)
        source_page = source / source_name
        if source_page.exists():
            title, h1 = page_signature(source_page)
            if title:
                add(slugify(title.rsplit(" - ", 1)[-1]), target)
            if h1:
                add(slugify(h1), target)
    return result


def analytics_markup(analytics_id: str) -> str:
    return f"""<!-- BEGIN MIGRATION GOOGLE ANALYTICS -->
<!-- Google tag (gtag.js) -->
<script async src="https://www.googletagmanager.com/gtag/js?id={analytics_id}"></script>
<script>
  window.dataLayer = window.dataLayer || [];
  function gtag(){{dataLayer.push(arguments);}}
  gtag('js', new Date());
  gtag('config', '{analytics_id}');
</script>
<!-- END MIGRATION GOOGLE ANALYTICS -->"""


def navigation_patch() -> str:
    return """<!-- BEGIN GITHUB PAGES NAVIGATION FIX -->
<style id="github-pages-navigation-fix">
  #atIdViewHeader nav.plFg0c { visibility: visible !important; }
  #atIdViewHeader nav.plFg0c > ul > li { position: relative; }
  #atIdViewHeader nav.plFg0c > ul > li:hover > [role="group"],
  #atIdViewHeader nav.plFg0c > ul > li:focus-within > [role="group"] {
    display: block !important;
  }
  #atIdViewHeader .github-site-search {
    box-sizing: border-box;
    color: rgba(255,255,255,.87);
    display: table-cell;
    height: 56px;
    padding: 16px 18px 12px 12px;
    vertical-align: middle;
    width: 58px;
  }
  #atIdViewHeader .github-site-search:hover,
  #atIdViewHeader .github-site-search:focus { color: #fff; }
  #atIdViewHeader .github-site-search svg { display: block; height: 28px; width: 28px; }
  @media (max-width: 767px) {
    #atIdViewHeader .github-site-search { display: none; }
  }
</style>
<!-- END GITHUB PAGES NAVIGATION FIX -->"""


HIDDEN_NAV_STYLE = """<style id="page-navigation-disabled">
  #atIdViewHeader .DXsoRd,
  #atIdViewHeader nav.JzO0Vc,
  #atIdViewHeader nav.plFg0c,
  #atIdViewHeader .github-site-search,
  #atIdViewHeader .TxnWlb { display: none !important; }
</style>"""


def search_markup(github_url: str) -> str:
    host = urlsplit(github_url).netloc or "ffyyytt.github.io"
    query = quote(f"site:{host}", safe="")
    return (
        f'<a class="github-site-search" href="https://www.google.com/search?q={query}" '
        'aria-label="Search this site" title="Search this site">'
        '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">'
        '<circle cx="10.5" cy="10.5" r="6.5" fill="none" stroke="currentColor" stroke-width="2.4"></circle>'
        '<path d="M15.4 15.4L21 21" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"></path>'
        "</svg></a>"
    )


def insert_before_head_close(data: str, markup: str) -> str:
    close = re.search(r"</head\s*>", data, re.IGNORECASE)
    if not close:
        fail("HTML page is missing </head>")
    return data[: close.start()] + "\n" + markup + "\n" + data[close.start() :]


def replace_header(data: str, header: str) -> str:
    match = HEADER_RE.search(data)
    if not match:
        return data
    return data[: match.start()] + header + data[match.end() :]


def prepare_html(
    data: str,
    *,
    analytics_id: str,
    github_url: str,
    hide_navigation: bool,
) -> str:
    data = NOINDEX_RE.sub("", data)
    data = MIGRATION_GA_RE.sub("\n", data)
    data = NAV_PATCH_RE.sub("\n", data)
    data = HIDDEN_NAV_RE.sub("\n", data)
    data = SEARCH_RE.sub("", data)
    data = GA_URL_RE.sub(lambda match: match.group(1) + analytics_id, data)
    data = GA_CONFIG_RE.sub(lambda match: match.group(1) + analytics_id + match.group(2), data)

    if not (GA_URL_RE.search(data) and GA_CONFIG_RE.search(data)):
        head = re.search(r"<head\b[^>]*>", data, re.IGNORECASE)
        if not head:
            fail("HTML page is missing <head>")
        data = data[: head.end()] + "\n" + analytics_markup(analytics_id) + "\n" + data[head.end() :]

    data = re.sub(
        r"(<nav\b[^>]*\bclass=['\"][^'\"]*\bplFg0c\b[^'\"]*['\"][^>]*\bstyle=['\"])"
        r"([^'\"]*)(['\"])",
        lambda match: match.group(1)
        + re.sub(
            r"visibility\s*:\s*hidden\s*;?",
            "visibility: visible;",
            match.group(2),
            flags=re.IGNORECASE,
        )
        + match.group(3),
        data,
        count=1,
        flags=re.IGNORECASE,
    )
    data = insert_before_head_close(data, navigation_patch())
    if hide_navigation:
        data = insert_before_head_close(data, HIDDEN_NAV_STYLE)

    desktop = DESKTOP_NAV_RE.search(data)
    if desktop:
        data = data[: desktop.end()] + search_markup(github_url) + data[desktop.end() :]
    return data


def quote_relative(path: str) -> str:
    return "/".join(quote(part, safe="!$&'()*+,-._~") for part in path.split("/"))


def relative_url(target: Path, page: Path, query: str = "", fragment: str = "") -> str:
    relative = os.path.relpath(target, page.parent).replace(os.sep, "/")
    return urlunsplit(("", "", quote_relative(relative), query, fragment))


def choose_candidate(candidates: list[Path], page: Path) -> Path | None:
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]
    parent_parts = {part.casefold() for part in page.parent.parts}
    return max(
        candidates,
        key=lambda candidate: (
            sum(part.casefold() in parent_parts for part in candidate.parent.parts),
            -len(os.path.relpath(candidate, page.parent).split(os.sep)),
            candidate.as_posix(),
        ),
    )


def repair_page_links(
    page: Path,
    output: Path,
    page_map: dict[str, Path],
    directory_map: dict[str, Path],
    slug_map: dict[str, Path],
    file_index: dict[str, list[Path]],
    google_site: str,
) -> tuple[int, list[str], list[str]]:
    data = page.read_text(encoding="utf-8", errors="replace")
    changes = 0
    unresolved: list[str] = []
    remaining_google: list[str] = []
    google = urlsplit(google_site.rstrip("/"))
    google_prefix = google.path.rstrip("/")

    aliases = {
        OLD_LOGO.casefold(): Path(CANONICAL_LOGO),
        CANONICAL_LOGO.casefold(): Path(CANONICAL_LOGO),
    }

    def mapped_local_path(decoded: str) -> Path | None:
        normalized = decoded.replace("\\", "/").lstrip("./")
        while normalized.startswith("PUBLISHED/"):
            normalized = normalized[len("PUBLISHED/") :]
        pure = PurePosixPath(normalized)
        if not pure.parts:
            return None
        basename = pure.name

        if basename.casefold() in aliases and len(pure.parts) == 1:
            return aliases[basename.casefold()]
        if normalized in page_map:
            return page_map[normalized]
        if basename in page_map and len(pure.parts) == 1:
            return page_map[basename]
        first = pure.parts[0]
        if first in directory_map:
            return directory_map[first].joinpath(*pure.parts[1:])
        return None

    def replace(match: re.Match[str]) -> str:
        nonlocal changes
        value = html.unescape(match.group("url")).strip()
        if not value or value.startswith(("#", "//", "mailto:", "tel:", "javascript:", "data:")):
            return match.group(0)
        split = urlsplit(value)
        target: Path | None = None

        if split.scheme in {"http", "https"} and split.netloc.casefold() == google.netloc.casefold():
            if split.path == google_prefix or split.path.startswith(google_prefix + "/"):
                tail = unquote(split.path[len(google_prefix) :]).strip("/").casefold()
                target = slug_map.get(tail) or slug_map.get(slugify(PurePosixPath(tail).name))
                if target is None:
                    remaining_google.append(value)
                    return match.group(0)
            else:
                return match.group(0)
        elif split.scheme or split.netloc or split.path.startswith("/"):
            return match.group(0)
        else:
            decoded = unquote(split.path)
            target = mapped_local_path(decoded)
            if target is None:
                direct = (page.parent / decoded).resolve()
                try:
                    direct.relative_to(output.resolve())
                except ValueError:
                    direct = Path("/__outside__")
                if direct.exists():
                    return match.group(0)
                target_abs = choose_candidate(file_index.get(PurePosixPath(decoded).name.casefold(), []), page)
                if target_abs is not None:
                    target = target_abs.relative_to(output)

        if target is None:
            if split.path:
                unresolved.append(value)
            return match.group(0)
        target_abs = output / target
        if not target_abs.exists():
            unresolved.append(value)
            return match.group(0)
        rebuilt = relative_url(target_abs, page, split.query, split.fragment)
        if rebuilt == value:
            return match.group(0)
        changes += 1
        return f"{match.group('prefix')}{match.group('quote')}{rebuilt}{match.group('quote')}"

    page.write_text(URL_ATTR_RE.sub(replace, data), encoding="utf-8")
    return changes, sorted(set(unresolved)), sorted(set(remaining_google))


def repair_google_site_links_only(
    page: Path,
    output: Path,
    slug_map: dict[str, Path],
    google_site: str,
) -> tuple[int, list[str]]:
    """Rewrite same-site Google URLs without touching other attributes."""
    data = page.read_text(encoding="utf-8", errors="replace")
    changes = 0
    remaining: list[str] = []
    google = urlsplit(google_site.rstrip("/"))
    google_prefix = google.path.rstrip("/")

    def replace(match: re.Match[str]) -> str:
        nonlocal changes
        value = html.unescape(match.group("url")).strip()
        split = urlsplit(value)
        if split.scheme not in {"http", "https"} or split.netloc.casefold() != google.netloc.casefold():
            return match.group(0)
        if split.path != google_prefix and not split.path.startswith(google_prefix + "/"):
            return match.group(0)
        tail = unquote(split.path[len(google_prefix) :]).strip("/").casefold()
        target = slug_map.get(tail) or slug_map.get(slugify(PurePosixPath(tail).name))
        if target is None or not (output / target).exists():
            remaining.append(value)
            return match.group(0)
        rebuilt = relative_url(output / target, page, "", split.fragment)
        if rebuilt != value:
            changes += 1
        return f"{match.group('prefix')}{match.group('quote')}{rebuilt}{match.group('quote')}"

    page.write_text(URL_ATTR_RE.sub(replace, data), encoding="utf-8")
    return changes, sorted(set(remaining))


def is_publication_path(path: Path) -> bool:
    return bool(path.parts) and path.parts[0].casefold() == "publications"


def manifest(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): sha256(path)
        for path in root.rglob("*")
        if path.is_file()
    }


def sitemap_url(base_url: str, relative: Path) -> str:
    return base_url.rstrip("/") + "/" + "/".join(quote(part, safe="!$&'()*+,-._~") for part in relative.parts)


def write_sitemap(root: Path, base_url: str) -> None:
    index = root / "index.html"
    home_date = datetime.fromtimestamp(index.stat().st_mtime).date().isoformat() if index.exists() else datetime.now().date().isoformat()
    rows = [(base_url.rstrip("/") + "/", home_date, "1.00")]
    for page in sorted(root.rglob("*.html")):
        relative = page.relative_to(root)
        if relative.as_posix() == "index.html" or page.name.startswith("google"):
            continue
        rows.append(
            (
                sitemap_url(base_url, relative),
                datetime.fromtimestamp(page.stat().st_mtime).date().isoformat(),
                "0.80" if len(relative.parts) == 1 else "0.64",
            )
        )
    body = "\n".join(
        "  <url>\n"
        f"    <loc>{html.escape(url)}</loc>\n"
        f"    <lastmod>{lastmod}</lastmod>\n"
        f"    <priority>{priority}</priority>\n"
        "  </url>"
        for url, lastmod, priority in rows
    )
    (root / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{body}\n"
        "</urlset>\n",
        encoding="utf-8",
    )
    (root / "robots.txt").write_text(
        f"User-agent: *\nAllow: /\n\nSitemap: {base_url.rstrip('/')}/sitemap.xml\n",
        encoding="utf-8",
    )


def validate(
    root: Path,
    google_site: str,
    enforce_hidden_navigation_on: set[Path],
) -> dict[str, object]:
    broken: list[dict[str, str]] = []
    google_links: list[dict[str, str]] = []
    publication_nav_issues: list[str] = []
    checked = 0
    google_prefix = google_site.rstrip("/")

    for page in sorted(root.rglob("*.html")):
        if page.name.startswith("google"):
            continue
        relative = page.relative_to(root).as_posix()
        data = page.read_text(encoding="utf-8", errors="replace")
        parser = _NoopParser()
        parser.feed(data)
        if page.resolve() in enforce_hidden_navigation_on and "page-navigation-disabled" not in data:
            publication_nav_issues.append(relative)
        for match in URL_ATTR_RE.finditer(data):
            value = html.unescape(match.group("url")).strip()
            if value.startswith(google_prefix):
                google_links.append({"page": relative, "link": value})
            split = urlsplit(value)
            if (
                not value
                or split.scheme
                or split.netloc
                or value.startswith(("#", "//", "mailto:", "tel:", "javascript:", "data:"))
                or not split.path
            ):
                continue
            checked += 1
            decoded = unquote(split.path)
            target = (root / decoded.lstrip("/")) if decoded.startswith("/") else (page.parent / decoded)
            if not target.exists():
                broken.append({"page": relative, "link": value})
    return {
        "html_pages": len([page for page in root.rglob("*.html") if not page.name.startswith("google")]),
        "checked_local_references": checked,
        "broken_local_references": broken,
        "google_sites_links": google_links,
        "publication_navigation_issues": publication_nav_issues,
    }


def safe_remove_output(path: Path) -> None:
    resolved = path.resolve()
    forbidden = {Path("/").resolve(), Path.cwd().resolve(), Path.home().resolve()}
    if resolved in forbidden or len(resolved.parts) < 3:
        fail(f"refusing to remove broad output path: {resolved}")
    if resolved.is_dir():
        shutil.rmtree(resolved)
    elif resolved.exists():
        resolved.unlink()


def write_output(stage: Path, output: Path, force: bool) -> None:
    if output.suffix.casefold() == ".zip":
        fail("--output must be a folder, not a .zip file")
    if output.exists():
        if not force:
            fail(f"output already exists (use --force to replace it): {output}")
        safe_remove_output(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(stage, output, copy_function=shutil.copy2)


def git_command(repo: Path, *arguments: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    try:
        result = subprocess.run(
            ["git", "-C", str(repo), *arguments],
            check=False,
            capture_output=True,
            text=True,
        )
    except FileNotFoundError:
        fail("git was not found; install Git or run again without --push")
    if check and result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or "unknown Git error"
        fail(f"git {' '.join(arguments)} failed: {detail}")
    return result


def commit_and_push(repo: Path, message: str) -> dict[str, str]:
    if not (repo / ".git").exists():
        fail("--push requires --repo to be a cloned Git repository containing .git")
    inside = git_command(repo, "rev-parse", "--is-inside-work-tree").stdout.strip()
    if inside != "true":
        fail("--push output is not a Git working tree")

    git_command(repo, "add", "-A")
    staged = git_command(repo, "diff", "--cached", "--quiet", check=False)
    if staged.returncode == 0:
        git_command(repo, "push")
        return {
            "status": "pushed (no new commit)",
            "commit": git_command(repo, "rev-parse", "--short", "HEAD").stdout.strip(),
        }
    if staged.returncode != 1:
        detail = staged.stderr.strip() or staged.stdout.strip() or "unknown Git diff error"
        fail(f"git diff --cached --quiet failed: {detail}")

    git_command(repo, "commit", "-m", message)
    git_command(repo, "push")
    return {
        "status": "pushed",
        "commit": git_command(repo, "rev-parse", "--short", "HEAD").stdout.strip(),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Convert a Google Sites export to the ffyyytt.github.io repository layout.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("published", type=Path, help="Google Sites export directory or ZIP")
    parser.add_argument(
        "--repo",
        "--base",
        dest="base",
        metavar="REPO",
        type=Path,
        help="current cloned GitHub Pages repo folder (ZIP also accepted for compatibility)",
    )
    parser.add_argument("--output", type=Path, required=True, help="new GitHub repository folder")
    parser.add_argument(
        "--only",
        action="append",
        default=[],
        metavar="PAGE",
        help="update only this page (repeatable; filename or stem)",
    )
    parser.add_argument("--page-map", action="append", default=[], type=parse_mapping, metavar="SOURCE=DEST")
    parser.add_argument("--asset-map", action="append", default=[], type=parse_mapping, metavar="SOURCE=DEST")
    parser.add_argument("--analytics-id", default=DEFAULT_ANALYTICS_ID)
    parser.add_argument("--github-url", default=DEFAULT_GITHUB_URL)
    parser.add_argument("--google-site", default=DEFAULT_GOOGLE_SITE)
    parser.add_argument(
        "--use-export-navigation",
        action="store_true",
        help="do not preserve the existing GitHub header when updating an existing page",
    )
    parser.add_argument("--no-sitemap", action="store_true", help="do not rebuild sitemap.xml")
    parser.add_argument("--allow-broken", action="store_true", help="write output even if local links are broken")
    parser.add_argument("--force", action="store_true", help="replace an existing output path")
    parser.add_argument(
        "--push",
        action="store_true",
        help="after validation, commit all generated changes and run git push",
    )
    parser.add_argument(
        "--commit-message",
        default="Update website from Google Sites",
        help="commit message used with --push",
    )
    return parser


def main() -> None:
    args = build_parser().parse_args()
    if args.only and args.base is None:
        fail("--only requires --repo so unselected pages can be preserved")
    if args.push and args.base is None:
        fail("--push requires --repo to be a cloned Git repository")
    if args.output.suffix.casefold() == ".zip":
        fail("--output must be a folder, not a .zip file")
    if not re.fullmatch(r"G-[A-Z0-9]+", args.analytics_id, re.IGNORECASE):
        fail(f"invalid Google Analytics measurement ID: {args.analytics_id}")
    github_url = args.github_url.rstrip("/") + "/"

    with ExitStack() as stack:
        source = content_root(args.published, stack, "published export")
        base = content_root(args.base, stack, "base") if args.base else None
        if args.push:
            if base is None or not (base / ".git").exists():
                fail("--push requires --repo to be a cloned Git repository containing .git")
            if git_command(base, "status", "--porcelain").stdout.strip():
                fail("--push requires a clean --repo; commit or stash its current changes first")
        stage = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="github-site-output-")))
        if base:
            shutil.copytree(base, stage, dirs_exist_ok=True, copy_function=shutil.copy2)

        page_map = infer_page_map(source, args.page_map)
        directory_map = infer_directory_map(source, page_map, args.asset_map)
        selected_pages = select_pages(source, page_map, args.only)
        before = manifest(stage)

        needed_directories: set[str]
        if args.only:
            needed_directories = set()
            for page in selected_pages:
                needed_directories.update(referenced_source_directories(page, source))
        else:
            needed_directories = {
                directory.name
                for directory in source.iterdir()
                if directory.is_dir() and directory.name != "__MACOSX"
            }

        copied_assets = 0
        for name in sorted(needed_directories):
            source_directory = source / name
            target_directory = stage / directory_map.get(name, Path(name))
            copied_assets += copy_tree_merge(source_directory, target_directory)

        if not args.only:
            for source_file in sorted(source.iterdir()):
                if (
                    not source_file.is_file()
                    or source_file.suffix.casefold() == ".html"
                    or source_file.name in {CANONICAL_LOGO, OLD_LOGO}
                ):
                    continue
                target_file = stage / source_file.name
                if not target_file.exists() or sha256(source_file) != sha256(target_file):
                    shutil.copy2(source_file, target_file)
                    copied_assets += 1

        canonical_source = source / CANONICAL_LOGO
        old_logo_source = source / OLD_LOGO
        if canonical_source.exists():
            target = stage / CANONICAL_LOGO
            if not target.exists() or sha256(canonical_source) != sha256(target):
                shutil.copy2(canonical_source, target)
                copied_assets += 1
        elif old_logo_source.exists():
            shutil.copy2(old_logo_source, stage / CANONICAL_LOGO)
            copied_assets += 1
        old_logo_target = stage / OLD_LOGO
        if old_logo_target.exists():
            old_logo_target.unlink()

        slug_map = build_google_slug_map(source, page_map)
        updated: list[Path] = []
        for source_page in selected_pages:
            destination = page_map[source_page.name]
            destinations = [destination]
            if source_page.name == "CV.html":
                destinations.append(Path("index.html"))
            raw = source_page.read_text(encoding="utf-8", errors="replace")
            for target_relative in destinations:
                target = stage / target_relative
                target.parent.mkdir(parents=True, exist_ok=True)
                data = raw
                if base and target.exists() and not args.use_export_navigation:
                    existing_header = HEADER_RE.search(target.read_text(encoding="utf-8", errors="replace"))
                    if existing_header:
                        data = replace_header(data, existing_header.group(0))
                data = prepare_html(
                    data,
                    analytics_id=args.analytics_id.upper(),
                    github_url=github_url,
                    hide_navigation=is_publication_path(target_relative),
                )
                target.write_text(data, encoding="utf-8")
                updated.append(target)

        file_index: dict[str, list[Path]] = defaultdict(list)
        for path in stage.rglob("*"):
            if path.is_file():
                file_index[path.name.casefold()].append(path.resolve())

        rewritten = 0
        unresolved_during_rewrite: dict[str, list[str]] = {}
        google_during_rewrite: dict[str, list[str]] = {}
        for page in updated:
            count, unresolved, google_links = repair_page_links(
                page,
                stage,
                page_map,
                directory_map,
                slug_map,
                file_index,
                args.google_site,
            )
            rewritten += count
            relative = page.relative_to(stage).as_posix()
            if unresolved:
                unresolved_during_rewrite[relative] = unresolved
            if google_links:
                google_during_rewrite[relative] = google_links

        updated_paths = {page.resolve() for page in updated}
        for page in sorted(stage.rglob("*.html")):
            if page.name.startswith("google") or page.resolve() in updated_paths:
                continue
            count, google_links = repair_google_site_links_only(
                page,
                stage,
                slug_map,
                args.google_site,
            )
            rewritten += count
            if google_links:
                google_during_rewrite[page.relative_to(stage).as_posix()] = google_links

        # CV.html is the single source of truth for the homepage.  Copy only
        # after all rewrites so index.html is byte-for-byte identical.
        cv_page = stage / "CV.html"
        if cv_page.exists():
            shutil.copy2(cv_page, stage / "index.html")

        if not args.no_sitemap:
            write_sitemap(stage, github_url)

        validation = validate(
            stage,
            args.google_site,
            {page.resolve() for page in updated if is_publication_path(page.relative_to(stage))},
        )
        after = manifest(stage)
        changed = sorted(path for path in before.keys() & after.keys() if before[path] != after[path])
        added = sorted(after.keys() - before.keys())
        removed = sorted(before.keys() - after.keys())
        summary = {
            "output": str(args.output.resolve()),
            "updated_source_pages": [page.name for page in selected_pages],
            "rewritten_references": rewritten,
            "copied_or_updated_assets": copied_assets,
            "changed_files": changed,
            "added_files": added,
            "removed_files": removed,
            "unresolved_during_rewrite": unresolved_during_rewrite,
            "google_sites_during_rewrite": google_during_rewrite,
            **validation,
        }
        has_errors = bool(
            validation["broken_local_references"]
            or validation["google_sites_links"]
            or validation["publication_navigation_issues"]
            or unresolved_during_rewrite
            or google_during_rewrite
        )
        if has_errors and not args.allow_broken:
            print(json.dumps(summary, indent=2, ensure_ascii=False))
            fail("validation failed; output was not written (use --allow-broken to override)")
        write_output(stage, args.output.resolve(), args.force)
        if args.push:
            summary["git"] = commit_and_push(args.output.resolve(), args.commit_message)
        print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
