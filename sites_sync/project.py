"""Use the site's own logo on individual project pages."""
import re
from html import escape
from lxml import html

DETAILS = ('projects/', 'artificial-intelligence/ai-papers/',
           'information-security/is-papers/', 'mathematics/m-papers/', 'Publications/')

def apply_layout(root):
    home = html.parse(str(root/'index.html'))
    logos = home.xpath('//header//a[@class="brand"]/img/@src')
    for page in root.rglob('*.html'):
        name = page.relative_to(root).as_posix()
        if not name.startswith(DETAILS):
            continue
        if not name.startswith('Publications/') and not page.parent.relative_to(root).as_posix().startswith(DETAILS):
            continue
        body = page.read_text(encoding='utf8')
        if '<header' not in body:  # legacy redirects
            continue
        prefix = '../' * name.count('/')
        icon = (f'<img src="{prefix}{escape(logos[0])}" width="44" height="44" style="object-fit:contain;display:block" alt="">'
                if logos else 'Home')
        link = (f'<a class="project-home" href="{prefix}index.html" aria-label="Home" title="Home" '
                'style="position:absolute;top:8px;left:12px;z-index:1001;display:block;background:white;border-radius:50%;padding:4px">'
                + icon + '</a>')
        body,n = re.subn(r'<header id="(?:mirror-nav|atIdViewHeader)">.*?</header>', '', body, count=1, flags=re.S)
        if not n:
            raise ValueError('Unknown project header on '+name)
        body = re.sub(r'<body\b[^>]*>',lambda m:m[0]+link+'<div style="height:64px" aria-hidden="true"></div>',body,count=1)
        page.write_text(body,encoding='utf8')
