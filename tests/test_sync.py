import unittest
import io
import zipfile
from unittest.mock import patch
from sync import parse_entry, check_transition, check_zip, discover_repos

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

    def test_v_prefix_and_platform_filename(self):
        self.assets[0]['name'] = 'example-v1.0.0-win32-x64.zip'
        self.assets[0]['browser_download_url'] = 'https://github.com/author/repo/releases/download/v1.0.0/example-v1.0.0-win32-x64.zip'
        self.assertEqual(self.parse()['archive']['size'], 100)

    def test_encoded_plus(self):
        self.entry['version'] = '1.0.0+build'
        self.assets[0]['name'] = 'example-1.0.0+build.zip'
        self.assets[0]['browser_download_url'] = 'https://github.com/author/repo/releases/download/v1.0.0%2Bbuild/example-1.0.0%2Bbuild.zip'
        item = parse_entry(self.entry, self.repo, 'v1.0.0+build', self.assets, 'app-example-1.0.0+build.entry.json')
        self.assertIn('%2B', item['archive']['url'])

    def test_digest_disambiguation(self):
        self.assets[0]['digest'] = 'sha256:' + 'a'*64
        self.assets.append(dict(name='other.zip', size=100, digest='sha256:'+'b'*64))
        self.assertEqual(self.parse()['archive']['sha256'], 'a'*64)

    def test_ambiguous_zip_rejected(self):
        self.assets.append(dict(name='other.zip', size=100))
        with self.assertRaises(ValueError): self.parse()

    def test_digest_mismatch_rejected(self):
        self.assets[0]['digest'] = 'sha256:'+'b'*64
        with self.assertRaises(ValueError): self.parse()

    def test_wrong_release_path_rejected(self):
        self.assets[0]['browser_download_url'] = self.assets[0]['browser_download_url'].replace('/author/repo/', '/other/repo/')
        with self.assertRaises(ValueError): self.parse()

    def test_zip_paths(self):
        for name in ('manifest.json', '../outside', '/absolute', 'C:/outside'):
            with self.subTest(name=name):
                data = io.BytesIO()
                with zipfile.ZipFile(data, 'w') as z:
                    z.writestr(name, '{}')
                if name == 'manifest.json':
                    check_zip(data.getvalue())
                else:
                    with self.assertRaises(ValueError): check_zip(data.getvalue())

    def test_invalid_zip(self):
        with self.assertRaises(zipfile.BadZipFile): check_zip(b'not a zip')

    def test_discovery_keeps_pending_and_deduplicates(self):
        report = {'discovered_unapproved': ['Author/Old'], 'repositories': [{'repository': 'Author/Seen'}]}
        with patch('sync.get_json', return_value={'items': [{'full_name': 'author/old'}, {'full_name': 'New/Repo'}]}):
            self.assertEqual(discover_repos(report), {'author/old':'Author/Old', 'author/seen':'Author/Seen', 'new/repo':'New/Repo'})

    def test_discovery_failure_keeps_pending(self):
        with patch('sync.get_json', side_effect=OSError('offline')):
            self.assertEqual(discover_repos({'discovered_unapproved': ['Author/Old']}), {'author/old':'Author/Old'})
