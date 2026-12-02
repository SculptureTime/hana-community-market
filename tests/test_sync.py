import unittest
from sync import parse_entry, check_transition

class SyncTest(unittest.TestCase):
    def setUp(self):
        self.repo = 'author/repo'
        self.name = 'app-example-1.0.0.entry.json'
        self.entry = dict(kind='app', id='example', version='1.0.0', name='Example', publisher='Author', permissions=[], archive=dict(size=100, sha256='a'*64, format='zip'))
        self.assets = [dict(name='app-example-1.0.0.zip', size=100, browser_download_url='https://github.com/author/repo/releases/download/v1.0.0/app-example-1.0.0.zip')]
    def parse(self):
        return parse_entry(self.entry, self.repo, 'v1.0.0', self.assets, self.name)
    def test_valid(self):
        self.assertEqual(self.parse()['archive']['sha256'], 'a'*64)
    def test_wrong_size(self):
        self.assets[0]['size'] = 101
        with self.assertRaises(ValueError): self.parse()
    def test_wrong_host(self):
        self.assets[0]['browser_download_url'] = 'https://example.com/bad.zip'
        with self.assertRaises(ValueError): self.parse()
    def test_replaced_version(self):
        old = self.parse()
        self.entry['archive']['sha256'] = 'b'*64
        with self.assertRaises(ValueError): check_transition(old, self.parse())
    def test_changed_permissions(self):
        old = self.parse()
        self.entry['permissions'] = [{'capability':'app/process.spawn'}]
        with self.assertRaises(ValueError): check_transition(old, self.parse())
    def test_alternative_filename(self):
        self.assets[0]['name'] = 'example-1.0.0.zip'
        self.assets[0]['browser_download_url'] = 'https://github.com/author/repo/releases/download/v1.0.0/example-1.0.0.zip'
        self.assertEqual(self.parse()['archive']['size'], 100)
