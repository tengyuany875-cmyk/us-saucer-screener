"""Navigation survives saved-page upgrades and daily asset regeneration."""
from html.parser import HTMLParser
from pathlib import Path
import tempfile
import unittest
from urllib.parse import urljoin
from site_navigation import add_navigation


class Navigation(HTMLParser):
    def __init__(self,source):
        super().__init__(); self.inside=False; self.links=[]; self.count=0; self.feed(source)
    def handle_starttag(self,tag,attrs):
        attrs=dict(attrs)
        if tag=='nav' and attrs.get('class')=='category-nav': self.inside=True; self.count+=1
        if tag=='a' and self.inside: self.links.append(attrs)
    def handle_endtag(self,tag):
        if tag=='nav': self.inside=False


class CategoryNavigationTests(unittest.TestCase):
    def test_saved_weekly_navigation_upgrades_in_place_and_regeneration_is_idempotent(self):
        old='<html><style>body{color:green}</style><main><!-- categories:start --><nav class="category-nav"><a href="index.html">週足</a><a href="daily.html">日足Ver.1</a></nav><!-- categories:end --><article id="candidate">AAPL 88.3</article><script>keep()</script></main></html>'
        page=add_navigation(old); parsed=Navigation(page)
        self.assertEqual(parsed.count,1); self.assertEqual([x['href'] for x in parsed.links],['index.html','daily-v2/'])
        self.assertEqual(parsed.links[0]['aria-current'],'page'); self.assertNotIn('aria-current',parsed.links[1])
        self.assertIn('<article id="candidate">AAPL 88.3</article><script>keep()</script>',page)
        self.assertEqual(add_navigation(page),page)

    def test_v2_regenerated_assets_resolve_both_categories_under_pages_subdirectory(self):
        from pullback_v2.publishing import copy_assets
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); copy_assets(root); first=(root/'index.html').read_text(encoding='utf-8')
            copy_assets(root); self.assertEqual((root/'index.html').read_text(encoding='utf-8'),first)
            parsed=Navigation(first); self.assertEqual(parsed.count,1); self.assertEqual(len(parsed.links),2)
            base='https://example.github.io/us-saucer-screener/daily-v2/'
            self.assertEqual([urljoin(base,x['href']) for x in parsed.links],[
                'https://example.github.io/us-saucer-screener/index.html',base])
            self.assertNotIn('aria-current',parsed.links[0]); self.assertEqual(parsed.links[1]['aria-current'],'page')
            self.assertIn('日足押し目（Ver.2）',first)

    def test_legacy_view_keeps_its_contents_but_is_not_a_main_menu_destination(self):
        from pullback_ui import page
        source=page('比較用','', '<article>Ver.1 result</article><a href="daily.html">保存済み候補</a>')
        parsed=Navigation(source)
        self.assertEqual([x['href'] for x in parsed.links],['index.html','daily-v2/'])
        self.assertTrue(all('aria-current' not in x for x in parsed.links))
        self.assertIn('<article>Ver.1 result</article><a href="daily.html">保存済み候補</a>',source)


if __name__=='__main__': unittest.main()
