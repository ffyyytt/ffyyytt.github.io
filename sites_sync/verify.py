"""Verify every local path and test the rendered site with external requests disabled."""

import json
import os
import shutil
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit

from lxml import html
from destination import audit
from mirror import DRIVE, HOME, require
from playwright.sync_api import sync_playwright


def inspect(root):
    audit(root)
    stats = json.loads((root / "mirror-status.json").read_text(encoding="utf-8"))["pages"]
    pages = sorted(root.rglob("index.html"))
    require(len(pages) == len(stats) + 1, "Missing pages")
    count = 0
    for page in pages:
        doc = html.document_fromstring(page.read_text(encoding="utf-8"))
        key = page.parent.relative_to(root).as_posix()
        entry = stats[HOME if key == "." else key]
        require(len(doc.xpath("//main//img")) == entry["images"], f"Missing pictures on {page}")
        require(
            len(doc.xpath("//script")) == 2
            and doc.xpath("//script/@src")[1].endswith("assets/analytics.js")
            and doc.xpath("//script/@src")[0].endswith("assets/menu.js"),
            "Unexpected script",
        )
        for src in doc.xpath("//iframe/@src"):
            require(DRIVE.fullmatch(src), f"Unsafe frame on {page}")
        for src in doc.xpath("//@href|//@src"):
            u = urlsplit(src)
            if u.scheme or u.netloc:
                require(u.scheme in ("https", "http", "mailto", "tel"), f"Invalid URL on {page}")
                continue
            if not u.path:
                continue
            target = (page.parent / unquote(u.path)).resolve()
            if target.is_dir():
                target = target / "index.html"
            require(
                target.is_relative_to(root) and target.is_file(), f"Broken link on {page}: {src}"
            )
            count += 1
    print(f"Verified {count} local references across {len(pages)} HTML files.")
    return pages


def browser_test(root, pages):
    with sync_playwright() as pw:
        executable = os.getenv("CHROME_BIN") or shutil.which("google-chrome")
        browser = pw.chromium.launch(executable_path=executable)
        page = browser.new_page()
        page.set_default_timeout(10000)
        page.route("https://**", lambda r: r.abort())
        page.route("http://**", lambda r: r.abort())
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        for width in (1366, 390):
            page.set_viewport_size({"width": width, "height": 864})
            for path in pages:
                page.goto(path.as_uri(), wait_until="load")
                issues = page.evaluate("""() => {
                  const issues = [];
                  const heading = document.querySelector('main h1');
                  if (!heading || !heading.innerText.trim() || !heading.checkVisibility() ||
                      !heading.offsetWidth) issues.push('hidden heading');
                  if (document.documentElement.scrollWidth > innerWidth+2)
                    issues.push('overflow '+document.documentElement.scrollWidth);
                  for (const img of document.images)
                    if (!img.naturalWidth || !img.naturalHeight || !img.complete)
                      issues.push('bad image '+img.getAttribute('src'));
                  for (const css of document.querySelectorAll('link[rel="stylesheet"]'))
                    if (css.href.startsWith('file:') && !css.sheet) issues.push('missing CSS');
                  return issues;
                }""")
                if issues:
                    errors.append(f"{path.relative_to(root)} at {width}px: {issues}")
            for detail in root.rglob("*.html"):
                if 'class="project-home"' not in detail.read_text(encoding="utf8"):
                    continue
                page.goto(detail.as_uri(),wait_until="domcontentloaded")
                require(not page.locator("nav, #mirror-nav").count(), "Menu on "+str(detail))
                page.locator(".project-home").click()
                page.wait_for_url((root / "index.html").as_uri())
            print(f"Rendered {len(pages)} pages at {width}px")
            page.goto((root / "index.html").as_uri())
            if width < 1000:
                page.locator("#mirror-nav .mobile").click()
            page.locator("#mirror-nav .group button").first.click()
            page.locator("#mirror-nav .sub a").first.click()
            page.wait_for_url("**/artificial-intelligence/ai-papers/index.html")
            page.locator(".brand").click()
            page.wait_for_url((root / "index.html").as_uri())
        browser.close()
        require(not errors, "\n".join(errors))
        print("Desktop and mobile checks passed.")


if __name__ == "__main__":
    directory = Path(sys.argv[1] if len(sys.argv) > 1 else "dist").resolve()
    browser_test(directory, inspect(directory))
