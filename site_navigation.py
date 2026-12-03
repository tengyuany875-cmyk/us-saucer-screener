"""Shared category navigation; standard library only for weekly compatibility."""
import re

NAV_CSS = """
.category-nav { display:grid; grid-template-columns:1fr 1fr; gap:4px; padding:4px;
  margin-bottom:22px; border:1px solid var(--line); border-radius:12px; background:var(--surface,var(--paper,#fff)); }
.category-nav a { display:flex; align-items:center; justify-content:center; min-height:46px;
  padding:6px 4px; border-radius:8px; color:var(--muted); text-decoration:none; font-size:13px; font-weight:600; text-align:center; }
.category-nav a[aria-current="page"] { color:var(--accent,var(--green,#166e56)); background:var(--accent-soft,var(--light,#eaf4ee)); }
@media(max-width:350px) { .category-nav a { font-size:12px; } }
"""


def nav(active: str, prefix: str = '') -> str:
    return '<nav class="category-nav" aria-label="スクリーナーのカテゴリー">' + ''.join(
        f'<a href="{prefix}{path}"' + (' aria-current="page"' if key == active else '') + f'>{label}</a>'
        for key,path,label in [('weekly','index.html','週足ソーサーボトム'),('daily','daily-v2/','日足押し目（Ver.2）')]) + '</nav>'


def add_navigation(source: str, active: str = 'weekly', prefix: str = '') -> str:
    if '<main>' not in source or '</style>' not in source:
        raise ValueError('Weekly HTML structure is unavailable')
    block='<!-- categories:start -->'+nav(active,prefix)+'<!-- categories:end -->'
    if '<!-- categories:start -->' in source:
        source=re.sub(r'<!-- categories:start -->.*?<!-- categories:end -->',lambda _:block,source,count=1,flags=re.S)
    elif re.search(r'<nav\b[^>]*class="category-nav"',source):
        source=re.sub(r'<nav\b[^>]*class="category-nav"[^>]*>.*?</nav>',lambda _:block,source,count=1,flags=re.S)
    else:
        source=source.replace('<main>','<main>'+block,1)
    style='/* categories:style:start */'+NAV_CSS+'/* categories:style:end */'
    if '/* categories:style:start */' in source:
        return re.sub(r'/\* categories:style:start \*/.*?/\* categories:style:end \*/',lambda _:style,source,count=1,flags=re.S)
    return source.replace('</style>',style+'</style>',1)
