"""GitHub-specific configuration, independent of the Google Sites source."""
import json
import os
import posixpath
import re
import shutil
from html import escape
from pathlib import Path
from urllib.parse import quote

HERE = Path(__file__).resolve().parent
SITE = 'https://ffyyytt.github.io/'
TAG = 'G-HEFX4ERE73'
VERIFY = 'google9f2d100d3fdad671.html'
AI = 'artificial-intelligence/ai-papers'
IS = 'information-security/is-competitions'
EXTRAS = {
    'blog/Brussels/Brussels.html': ('blogs', 'Brussels'),
    'blog/PhD rejection.html': ('blogs', 'PhD rejection'),
    'blog/TensorFlow vs PytTorch.html': ('blogs', 'TensorFlow vs PyTorch'),
    'Publications/duong2024action.html': (AI, 'Action Recognition Using Temporal Shift Module and Ensemble'),
    'Publications/duong2025scalable.html': (AI, 'Scalable Framework for Classifying AI-Generated Content'),
    'Information Security/IS Competitions/ECW2023.html': (IS, 'ECW 2023'),
}
ALIASES = json.loads((HERE/'legacy.json').read_text(encoding='utf8'))


def build(out, repo=None):
    repo = repo or HERE.parent
    primary = os.getenv('GITHUB_REPOSITORY', '').lower() == 'ffyyytt/ffyyytt.github.io'
    existing = primary or (repo/VERIFY).is_file() or any((repo/x).is_file() for x in EXTRAS)
    destinations = []
    def put(name, data):
        path = out/name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data, encoding='utf8')
    token = f'google-site-verification: {VERIFY}'
    if (repo/VERIFY).exists() and (repo/VERIFY).read_text().strip() != token:
        raise ValueError('Google verification file changed. Review before publishing.')
    put(VERIFY, token)
    put('robots.txt', 'User-agent: *\nAllow: /\n\nSitemap: '+SITE+'sitemap.xml\n')
    shutil.copyfile(HERE/'analytics.js', out/'assets/analytics.js')
    for file in sorted(out.rglob('index.html')):
        key = file.parent.relative_to(out).as_posix()
        prefix = '' if key == '.' else '../' * len(key.split('/'))
        canonical = SITE if key in ('.','cv') else SITE+quote(key)+'/'
        if key != 'cv':
            destinations.append(canonical)
        body = file.read_text(encoding='utf8')
        if os.getenv("GITHUB_REPOSITORY","").lower().endswith("/website-preview"):
            body = body.replace("</head>",'<meta name="robots" content="noindex"></head>',1)
        body = re.sub(r'<link rel="canonical"[^>]*>', '', body)
        body = body.replace("script-src 'self';", "script-src 'self' https://www.googletagmanager.com; connect-src https://*.google-analytics.com https://*.analytics.google.com https://*.googletagmanager.com;")
        body = body.replace('img-src \'self\' data:', 'img-src \'self\' https://*.google-analytics.com https://*.googletagmanager.com data:')
        head = (f'<link rel="canonical" href="{canonical}"><meta property="og:url" content="{canonical}">'
                f'<script defer src="{prefix}assets/analytics.js"></script>')
        body = body.replace('</head>', head+'</head>',1)
        links = [f'<li><a href="{prefix}{quote(old)}">{escape(title)}</a></li>'
                 for old,(parent,title) in EXTRAS.items() if existing and parent == key]
        if links:
            box = '<aside style="max-width:960px;margin:2rem auto;padding:1rem;font:17px/2 Lato,Arial,sans-serif"><strong>Archive</strong><ul>'+''.join(links)+'</ul></aside>'
            body = body.replace('</main>',box+'</main>',1)
        file.write_text(body,encoding='utf8')
    for old,key in ALIASES.items():
        dest = key+'/index.html' if key else 'index.html'
        if not (out/dest).is_file():
            raise ValueError(f'Update legacy mapping for {old} before removing {key}')
        target = quote(posixpath.relpath(dest,posixpath.dirname(old) or '.'))
        put(old, f'<!doctype html><meta charset="utf-8"><title>Moved</title><meta http-equiv="refresh" content="0;url={target}"><a href="{target}">Open page</a>')
    if existing:
        for old in EXTRAS:
            source = repo/old
            if not source.is_file() or source.is_symlink():
                raise ValueError('Original GitHub file missing: '+old)
            text = source.read_text(encoding='utf8')
            script = '../'*old.count('/')+'assets/analytics.js'
            text,n = re.subn(r'<!-- BEGIN MIGRATION GOOGLE ANALYTICS -->.*?<!-- END MIGRATION GOOGLE ANALYTICS -->',
                            f'<script defer src="{script}"></script>',text,flags=re.S)
            if n != 1 or 'googletagmanager.com/gtag/js' in text or 'G-K8TXT7TYVF' in text:
                raise ValueError('Unrecognized tracking block in '+old)
            put(old,text)
            destinations.append(SITE+quote(old))
        for name in json.loads((HERE/'photos.json').read_text()):
            src = repo/name
            if not src.is_file() or src.is_symlink() or repo.resolve() not in src.resolve().parents:
                raise ValueError('Missing legacy image: '+name)
            (out/name).parent.mkdir(exist_ok=True,parents=True)
            shutil.copyfile(src,out/name)
    put('sitemap.xml','<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'+
        ''.join('<url><loc>'+escape(url)+'</loc></url>\n' for url in destinations)+'</urlset>\n')
    print(f'GitHub Pages: {len(ALIASES)} legacy URLs, {len(EXTRAS) if existing else 0} archive pages.')


def audit(out):
    """Stop the build if a source tracker leaks or a legacy mapping breaks."""
    if (out/VERIFY).read_text().strip() != 'google-site-verification: '+VERIFY:
        raise ValueError('Missing Google site verification')
    if set(re.findall(r'\bG-[A-Z0-9]{10}\b',(out/'assets/analytics.js').read_text())) != {TAG}:
        raise ValueError('Unexpected Analytics ID')
    for file in out.rglob('*.html'):
        text = file.read_text(encoding='utf8')
        if 'G-K8TXT7TYVF' in text or 'googletagmanager.com/gtag/js' in text:
            raise ValueError('Source tracking code leaked: '+file.name)
        if file.name == 'index.html' or file.relative_to(out).as_posix() in EXTRAS:
            if text.count('assets/analytics.js') != 1:
                raise ValueError('Missing or duplicate analytics loader: '+str(file))
    for old,key in ALIASES.items():
        dest = key+'/index.html' if key else 'index.html'
        target = quote(posixpath.relpath(dest,posixpath.dirname(old) or '.'))
        if not (out/dest).is_file() or f'href="{target}"' not in (out/old).read_text():
            raise ValueError('Missing redirect: '+old)


def compare_live(fetch):
    """Check the existing destination before publishing, including after migration."""
    doc = fetch(SITE, public_host='ffyyytt.github.io', missing=True)
    if not doc:
        raise ValueError('GitHub Pages unavailable. Check the current deployment.')
    if b'assets/analytics.js' in doc:
        doc = fetch(SITE+'assets/analytics.js', public_host='ffyyytt.github.io')
    ids = set(re.findall(r'\bG-[A-Z0-9]{10}\b',doc.decode('utf-8')))
    if ids != {TAG}:
        raise ValueError(f'Live GitHub Analytics ID has changed: {sorted(ids)}. Review destination.py and analytics.js.')
    verification = fetch(SITE+VERIFY, public_host='ffyyytt.github.io')
    if verification.decode().strip() != 'google-site-verification: '+VERIFY:
        raise ValueError('Google verification mismatch on GitHub Pages')
