from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from lxml import html
from project import apply_layout

class LayoutTest(unittest.TestCase):
    def test_details(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            template='<html><body><header id="mirror-nav"><a class="brand"><img src="logo.png"></a><nav></nav></header><main>Content</main></body></html>'
            for key in ('','projects','projects/demo','artificial-intelligence/ai-papers','artificial-intelligence/ai-papers/example'):
                (root/key).mkdir(parents=True,exist_ok=True)
                (root/key/'index.html').write_text(template)
            apply_layout(root)
            for path in root.rglob('index.html'):
                doc=html.parse(str(path))
                if path.parent.parent in (root,root.parent) or path.parent.name=='ai-papers':
                    self.assertTrue(doc.xpath('//nav'))
                else:
                    self.assertFalse(doc.xpath('//nav'))
                    href=doc.xpath('//a[@class="project-home"]/@href')[0]
                    self.assertEqual((path.parent/href).resolve(),root/'index.html')
