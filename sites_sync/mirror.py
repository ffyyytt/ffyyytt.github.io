"""One-way static mirror of Duong Anh Kiet's published Google Site. Python 3.11+."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from html import escape
from pathlib import Path
from urllib.parse import quote, unquote, urljoin, urlsplit

from lxml import html

BASE = "https://sites.google.com/view/duonganhkiet"
ROOT = urlsplit(BASE).path
HOME = "cv"
REQUIRED = {HOME, "artificial-intelligence/ai-papers", "information-security", "mathematics"}
HERE = Path(__file__).resolve().parent
LIMIT = 120
HOSTS = {"sites.google.com", "www.gstatic.com", "ssl.gstatic.com", "lh3.googleusercontent.com"}
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36"
URLCSS = re.compile(r"""url\(\s*(['"]?)(https://[^)'"\s]+)\1\s*\)""")
DRIVE = re.compile(r"https://drive\.google\.com/file/d/([A-Za-z0-9_-]+)/preview(?:\?.*)?")
LOCK = threading.Lock()


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def page_url(key):
    return BASE + "/" + quote(key)


def route(url):
    """Return a safe relative directory, or None for an external link."""
    u = urlsplit(url)
    if u.netloc.lower() != "sites.google.com" or u.scheme not in ("http", "https"):
        return None
    path = unquote(u.path).rstrip("/")
    if path == ROOT:
        return HOME
    if not path.startswith(ROOT + "/"):
        return None
    key = path[len(ROOT) + 1 :]
    require(
        len(key) <= 400 and all(re.fullmatch(r"[\w-][\w.-]{0,100}", p) for p in key.split("/")),
        f"Unsafe or unsupported route {path!r}",
    )
    return key


def fetch(url, ref=BASE + "/", *, missing=False, public_host=None):
    """curl is preinstalled on the GitHub Ubuntu runner. Never read credentials."""
    u = urlsplit(url)
    require(
        u.scheme == "https" and u.netloc in ({public_host} if public_host else HOSTS),
        f"Unexpected host {u.netloc!r}",
    )
    args = [
        "curl",
        "-q",
        "--silent",
        "--show-error",
        "--globoff",
        "--compressed",
        "--connect-timeout",
        "10",
        "--max-time",
        "50",
        "--max-filesize",
        "30000000",
        "--proto",
        "=https",
        "--user-agent",
        UA,
        "--referer",
        ref,
        "--header",
        "Accept-Language: en-US,en;q=0.9",
        "--write-out",
        "%{http_code}",
        url,
    ]
    for n in range(3):
        p = subprocess.run(args, capture_output=True, timeout=60, check=False)
        code, data = p.stdout[-3:], p.stdout[:-3]
        if not p.returncode and code == b"200" and data:
            return data
        if not p.returncode and code == b"404" and missing:
            return None
        if code in {b"403", b"404"}:
            break
        if n < 2:
            time.sleep(2 ** (n + 1))
    raise RuntimeError(f"HTTP {code!r}, curl {p.returncode} on {u.netloc}/{u.path.split('/')[1]}")


def parse(data, key):
    doc = html.document_fromstring(data.decode("utf-8"))
    require(
        doc.xpath('//*[@data-sitename="duonganhkiet"]')
        and doc.xpath("//nav//a")
        and doc.xpath("//section[not(ancestor::footer)]//h1"),
        f"{key}: not a complete public page",
    )
    canonical = doc.xpath('//meta[@property="og:url"]/@content')
    require(canonical and route(canonical[0]) == key, f"{key}: unexpected canonical URL")
    require(
        doc.xpath("//head/style") and doc.xpath("//footer//section"),
        f"{key}: template changed or truncated",
    )
    return doc


def menu(doc):
    items = {}
    for a in doc.xpath("//nav//a[@data-level and @href]"):
        key = route(urljoin(BASE + "/", a.get("href")))
        if key:
            items.setdefault(key, " ".join(a.text_content().replace("\u200b", "").split()))
    require(
        REQUIRED <= items.keys(), "Navigation is incomplete. Check REQUIRED if renaming a page."
    )
    return items


def destinations(doc, key):
    for src in doc.xpath("//nav//a/@href | //section//a/@href"):
        dest = route(urljoin(page_url(key), src))
        if dest:
            yield dest


def image_ext(data):
    for magic, ext in [
        (b"\x89PNG\r\n\x1a\n", "png"),
        (b"\xff\xd8\xff", "jpg"),
        (b"GIF8", "gif"),
        (b"RIFF", "webp"),
        (b"\x00\x00\x00 ftypavif", "avif"),
    ]:
        if data.startswith(magic):
            return ext
    raise ValueError("Invalid image response")


class Mirror:
    def __init__(self, out):
        self.out = out
        self.assets = {}
        self.docs = {}
        self.stats = {}
        (out / "assets").mkdir(parents=True)
        for name in ["site.css", "menu.js"]:
            shutil.copyfile(HERE / name, out / "assets" / name)

    def asset(self, src, ref, css=False):
        if src in self.assets:
            return self.assets[src]
        data = fetch(src, ref)
        if css:
            require(
                b"{" in data and b"<html" not in data[:500].lower() and len(data) > 10000,
                "Invalid stylesheet",
            )
            data.decode("utf-8")
            ext = "css"
        else:
            ext = image_ext(data)
        name = f"assets/{digest(data)[:32]}.{ext}"
        with LOCK:
            if not (self.out / name).exists():
                (self.out / name).write_bytes(data)
            self.assets[src] = name
        return name

    def load(self, key, refresh=0):
        url = page_url(key)
        for suffix in ["", "?usp=sharing", "?authuser=0&mirror=" + str(time.time_ns())][refresh:]:
            try:
                return parse(fetch(url + suffix), key)
            except (RuntimeError, ValueError, OSError) as exc:
                print(f"{key}: {exc}. Refreshing source.", flush=True)
                last = exc
        raise RuntimeError(f"Could not mirror {key}") from last

    @staticmethod
    def pictures(doc, key):
        # Identify image blocks independently of short-lived signed URLs.
        nodes = doc.xpath("//section//img[not(ancestor::*[@data-embed-doc-id])]")
        if key == HOME:
            nodes.extend(doc.xpath("//nav//img")[:1])
        result = {}
        for img in nodes:
            ancestor = img.xpath("ancestor::*[@id][1]/@id")
            block = ancestor[0] if ancestor and not img.xpath("ancestor::nav") else "logo"
            token = (block, sum(1 for b, _ in result if b == block))
            result[token] = img
        return result

    def images(self):
        for attempt in range(4):
            pending = {}
            for key, doc in self.docs.items():
                for token, img in self.pictures(doc, key).items():
                    src = img.get("src") or img.get("data-src") or ""
                    require(src, f"Missing image URL on {key}")
                    img.set("src", src)
                    if src not in self.assets:
                        pending.setdefault(src, []).append((key, token, img))
            if not pending:
                return

            def download(src, pending=pending):
                try:
                    self.asset(src, page_url(pending[src][0][0]))
                    return True
                except (RuntimeError, ValueError, OSError) as exc:
                    print(f"{pending[src][0][0]}: {exc}", flush=True)
                    return False

            print(f"Downloading {len(pending)} images", flush=True)
            failed = {}
            with ThreadPoolExecutor(max_workers=4) as pool:
                for src, ok in zip(pending, pool.map(download, pending)):
                    if not ok:
                        for key, token, node in pending[src]:
                            failed.setdefault(key, []).append((token, node))
            if not failed:
                return
            require(attempt < 3, f"Unavailable images on {list(failed)}")
            for key, missing in failed.items():
                print("Refreshing expired image links on", key, flush=True)
                fresh = self.load(key, min(attempt + 1, 2))
                old = self.docs[key]
                ids = self.pictures(fresh, key)
                require(
                    ids.keys() == self.pictures(old, key).keys()
                    and fresh.xpath("//section//text()") == old.xpath("//section//text()"),
                    f"{key} changed during download. Retry after publication.",
                )
                for token, node in missing:
                    node.set("src", ids[token].get("src") or ids[token].get("data-src") or "")

    def crawl(self):
        # Discover pages from the public root, including linked detail pages.
        root = parse(fetch(BASE + "/"), HOME)
        self.nav = menu(root)
        todo = set(destinations(root, HOME)) | {HOME}
        with ThreadPoolExecutor(max_workers=4) as pool:
            while todo:
                require(len(self.docs) + len(todo) <= LIMIT, "Page limit reached")
                batch = sorted(todo)
                print(f"Fetching {len(batch)} pages", flush=True)
                todo.clear()
                for key, doc in zip(batch, pool.map(self.load, batch)):
                    require(
                        menu(doc) == self.nav,
                        f"Inconsistent menu on {key}. Retry after publication.",
                    )
                    self.docs[key] = doc
                    todo.update(destinations(doc, key))
                todo.difference_update(self.docs)
        require(REQUIRED <= self.docs.keys(), "Missing required pages")
        self.images()
        self.brand = root.findtext(".//title") or "FFYYTT"
        logos = self.docs[HOME].xpath("//nav//img/@src")
        self.logo = self.assets[logos[0]] if logos else None

    def navigation(self, key, prefix):
        def link(k):
            state = ' aria-current="page"' if k == key else ""
            return f'<a href="{prefix}{quote(k)}/index.html"{state}>{escape(self.nav[k])}</a>'

        title = escape(self.brand)
        icon = f'<img src="{prefix}{self.logo}" alt="">' if self.logo else ""
        parts = [
            f'<header id="mirror-nav"><div class="bar"><a class="brand" href="{prefix}index.html">{icon}{title}</a>',
            '<button type="button" class="mobile" aria-controls="links" aria-expanded="false">Menu ☰</button>',
            '<nav id="links" aria-label="Main">',
        ]
        parents = [k for k in self.nav if k.rpartition("/")[0] not in self.nav]
        for i, k in enumerate(parents):
            children = [j for j in self.nav if j.startswith(k + "/")]
            parts.append('<div class="group">' + link(k))
            if children:
                parts.append(
                    f'<button type="button" aria-expanded="false" aria-label="More {escape(self.nav[k])}" aria-controls="group{i}">▾</button>'
                )
                parts.append(
                    f'<div class="sub" id="group{i}">' + "".join(map(link, children)) + "</div>"
                )
            parts.append("</div>")
        return "".join(parts) + "</nav></div></header>"

    def embeds(self, section, key):
        for frame in section.xpath(".//iframe"):
            src = frame.get("data-src") or frame.get("src") or ""
            drive = DRIVE.fullmatch(src)
            if drive:
                box = frame.getparent()
                name = (frame.get("aria-label") or "Document").removeprefix("Drive, ")
                view = "https://drive.google.com/file/d/" + drive.group(1)
                box.clear()
                box.set("class", "mirror-pdf")
                a = html.Element("a", href=view + "/view", target="_blank", rel="noopener")
                a.text = "Open PDF ↗  " + name
                box.append(a)
                box.append(
                    html.Element("iframe", src=view + "/preview", title=name, loading="lazy")
                )
            else:
                coded = frame.xpath("ancestor::*[@data-code][1]")
                box = coded[0].getparent().getparent() if coded else frame
                replacement = html.Element("div", {"class": "mirror-embed"})
                if coded:
                    # Keep text from the math embed, never execute embedded code.
                    sub = html.document_fromstring(coded[0].get("data-code") or "<p></p>")
                    for node in sub.xpath("//script|//style"):
                        node.drop_tree()
                    for text in sub.xpath("//p"):
                        p = html.Element("p")
                        p.text = text.text_content()
                        replacement.append(p)
                a = html.Element("a", href=page_url(key), target="_blank", rel="noopener")
                a.text = "View original embed on Google Sites ↗"
                replacement.append(a)
                box.getparent().replace(box, replacement)
                print("Static fallback for custom embed:", key)

    def render(self, key, home=False):
        from copy import deepcopy

        doc = deepcopy(self.docs[key])
        target = self.out if home else self.out / key
        target.mkdir(parents=True, exist_ok=True)
        prefix = "" if home else "../" * len(key.split("/"))
        url = page_url(key)

        def css_urls(match):
            return 'url("' + prefix + self.asset(match[2], url) + '")'

        head = [
            '<!doctype html><html lang="en"><head><meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width, initial-scale=1">',
            '<meta name="referrer" content="strict-origin-when-cross-origin">',
            "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; img-src 'self' data: https://ssl.gstatic.com; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src https://fonts.gstatic.com data:; script-src 'self'; frame-src https://drive.google.com; base-uri 'none'; form-action 'none'\">",
            "<title>" + escape(doc.findtext(".//title") or self.brand) + "</title>",
        ]
        description = " ".join(
            " ".join(doc.xpath('//meta[@property="og:description"]/@content')).split()
        )[:220]
        if description:
            head.append(f'<meta name="description" content="{escape(description)}">')
        if not home and key == HOME:
            head.append(f'<link rel="canonical" href="{prefix}">')
        if self.logo:
            head.append(f'<link rel="icon" href="{prefix}{self.logo}">')
        styles = doc.xpath('//head/link[@rel="stylesheet"]/@href')
        require(any("www.gstatic.com/" in s for s in styles), "Missing layout CSS")
        for src in styles:
            path = (
                src
                if src.startswith("https://fonts.googleapis.com/")
                else prefix + self.asset(src, url, True)
            )
            head.append(f'<link rel="stylesheet" href="{escape(path)}">')
        for style in doc.xpath("//head/style"):
            text = URLCSS.sub(css_urls, style.text or "")
            require("</style" not in text.lower(), "Malformed style")
            head.append("<style>" + text + "</style>")
        head.append(
            f'<link rel="stylesheet" href="{prefix}assets/site.css"><script defer src="{prefix}assets/menu.js"></script></head><body>'
        )
        head.append(self.navigation(key, prefix))
        main = html.Element(
            "main",
            {"id": "mirror-content", "class": " ".join(doc.xpath("(//section)[1]/../@class"))},
        )
        footer = html.Element("footer")
        for section in doc.xpath("//section[not(ancestor::section)]"):
            is_footer = bool(section.xpath("ancestor::footer"))
            self.embeds(section, key)
            for row in section.xpath("./div/div[@tabindex]"):
                row.set("class", row.get("class", "") + " mirror-grid")
            for el in section.xpath(
                './/script|.//style|.//link|.//form|.//object|.//embed|.//base|.//meta|.//svg|.//a[@role="button" and starts-with(@href,"#")]/..'
            ):
                el.drop_tree()
            for el in section.iter():
                if not isinstance(el.tag, str):
                    continue
                for attr in list(el.attrib):
                    if attr not in (
                        "class",
                        "style",
                        "id",
                        "dir",
                        "lang",
                        "href",
                        "src",
                        "title",
                        "alt",
                        "target",
                        "rel",
                        "loading",
                        "colspan",
                        "rowspan",
                        "width",
                        "height",
                    ):
                        del el.attrib[attr]
                if el.get("style"):
                    el.set("style", URLCSS.sub(css_urls, el.get("style")))
                if el.tag == "img":
                    el.set("src", prefix + self.assets[el.get("src")])
                    el.set("alt", el.get("alt", ""))
                elif el.tag != "iframe":
                    el.attrib.pop("src", None)
                if el.tag == "a" and "href" in el.attrib:
                    src = el.get("href").strip()
                    if src.startswith("#"):
                        continue
                    absolute = urljoin(url, src)
                    parts = urlsplit(absolute)
                    dest = route(absolute)
                    if dest == HOME and "sites.google.com/view/duonganhkiet" in el.text_content():
                        # The CV lists both websites. Keep its explicit source link.
                        el.set("href", BASE + "/")
                        el.set("rel", "noopener noreferrer")
                    elif dest:
                        require(dest in self.docs, f"Unresolved link {dest}")
                        new = prefix + ("" if dest == HOME else quote(dest) + "/") + "index.html"
                        el.set("href", new + ("#" + parts.fragment if parts.fragment else ""))
                        el.attrib.pop("target", None)
                    elif parts.scheme in ("http", "https", "mailto", "tel"):
                        el.set("href", absolute)
                        el.set("rel", "noopener noreferrer")
                    else:
                        el.attrib.pop("href", None)
                elif el.tag != "a":
                    el.attrib.pop("href", None)
            (footer if is_footer else main).append(section)
        text = " ".join(main.text_content().split())
        if key == HOME:
            require("duong anh kiet" in text.lower() and len(text) > 500, "CV incomplete")
        self.stats[key] = {
            "chars": len(text),
            "images": len(main.xpath(".//img")),
            "pdfs": len(main.xpath(".//iframe")),
            "sections": len(main.xpath(".//section")),
        }
        body = "".join(
            html.tostring(x, encoding="unicode", with_tail=False) for x in (main, footer)
        )
        (target / "index.html").write_text(
            "\n".join(head) + body + "</body></html>", encoding="utf-8"
        )

    def build(self):
        self.crawl()
        for key in sorted(self.docs):
            self.render(key)
        self.render(HOME, home=True)
        # Discard orphaned image assets from a failed attempt with stale URLs.
        used = "".join(p.read_text(encoding="utf-8") for p in self.out.rglob("*.html"))
        for p in (self.out / "assets").iterdir():
            if p.name not in used:
                p.unlink()
        from destination import build as apply_github_settings
        apply_github_settings(self.out)
        from project import apply_layout
        apply_layout(self.out)
        files = {
            p.relative_to(self.out).as_posix(): digest(p.read_bytes())
            for p in sorted(self.out.rglob("*"))
            if p.is_file()
        }
        manifest = {
            "source": BASE,
            "sha256": digest(json.dumps(files, sort_keys=True).encode()),
            "pages": self.stats,
        }
        (self.out / "mirror-status.json").write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        return manifest


def check_release(new, previous=None, approve=False):
    """Refuse suspicious reductions. A manual override never skips build or browser tests."""
    pages = new["pages"]
    require(REQUIRED <= pages.keys(), "Required pages missing")
    if previous:
        require(
            previous["source"] == BASE and REQUIRED <= previous["pages"].keys(),
            "Wrong destination site",
        )
    if approve:
        return True
    if not previous:
        require(
            len(pages) >= 29
            and sum(p["images"] for p in pages.values()) >= 51
            and sum(p["pdfs"] for p in pages.values()) >= 9,
            "Initial snapshot smaller than baseline",
        )
        return True
    problems = []
    for key, old in previous["pages"].items():
        if key not in pages:
            problems.append(f"removed: {key}")
            continue
        page = pages[key]
        for metric in ("images", "pdfs", "sections"):
            if page[metric] < old[metric]:
                problems.append(f"{key}: fewer {metric}")
        if page["chars"] < old["chars"] * 0.75:
            problems.append(f"{key}: shorter text")
    require(
        not problems,
        "Review changes in Preview, then choose approve-reductions if intentional: "
        + ", ".join(problems),
    )
    return new["sha256"] != previous["sha256"]


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("dist"))
    parser.add_argument(
        "--mode", choices=["preview", "publish", "auto", "approve-reductions"], default="preview"
    )
    parser.add_argument("--live-url", default="")
    args = parser.parse_args()
    out = args.out.absolute()
    require(not out.exists(), f"Output exists: {out}. Choose an empty destination with --out.")
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as temp:
        staging = Path(temp) / "site"
        result = Mirror(staging).build()
        pages = result["pages"]
        summary = (
            f"{len(pages)} pages + root, {sum(x['images'] for x in pages.values())} content images, "
            f"{sum(x['pdfs'] for x in pages.values())} Drive embeds. SHA-256 {result['sha256']}"
        )
        print(summary)
        if os.getenv("GITHUB_STEP_SUMMARY"):
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf8") as file:
                print(summary, file=file)
                print("\n|Page|Characters|Images|PDFs|\n|---|---:|---:|---:|", file=file)
                for key, rec in sorted(pages.items()):
                    print(f"|{key}|{rec['chars']}|{rec['images']}|{rec['pdfs']}|", file=file)
        changed = True
        if args.mode != "preview":
            if args.live_url.rstrip("/") == "https://ffyyytt.github.io":
                from destination import compare_live
                compare_live(fetch)
            host = urlsplit(args.live_url).netloc
            require(host and args.live_url.startswith("https://"), "Expected HTTPS Pages URL")
            data = fetch(
                args.live_url.rstrip("/") + "/mirror-status.json", public_host=host, missing=True
            )
            require(
                data or args.mode != "auto", "Run publish manually once before enabling auto sync."
            )
            changed = check_release(
                result, json.loads(data) if data else None, args.mode == "approve-reductions"
            )
        print("New snapshot" if changed else "No changes. Skipping deployment.")
        staging.rename(out)
        if os.getenv("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf8") as file:
                print("changed=" + str(changed).lower(), file=file)


if __name__ == "__main__":
    run()
