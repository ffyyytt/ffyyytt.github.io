import unittest
from destination import SITE, TAG, VERIFY, compare_live


class DestinationTests(unittest.TestCase):
    def simulate(self, tag, migrated=False, verification=True):
        def fake(url, **kwargs):
            if url == SITE + VERIFY:
                return ('google-site-verification: '+VERIFY).encode() if verification else b'404'
            if url == SITE and migrated:
                return b'<script src="assets/analytics.js"></script>'
            return tag.encode()
        compare_live(fake)

    def test_old_and_new_home(self):
        for migrated in (False, True):
            self.simulate(TAG, migrated)

    def test_refuse_source_id(self):
        with self.assertRaises(ValueError):
            self.simulate('G-K8TXT7TYVF')

    def test_refuse_missing_verification(self):
        with self.assertRaises(ValueError):
            self.simulate(TAG, True, False)
