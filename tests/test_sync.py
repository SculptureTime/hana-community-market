import unittest
import io
import zipfile
from unittest.mock import patch
from sync import parse_entry, check_transition, check_zip, discover_repos, manifest_item, sync_manifest_release, PackageUnavailable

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

    def test_identical_digest_aliases(self):
        self.assets[0]['digest'] = 'sha256:' + 'a'*64
        self.assets.append(dict(name='alias.zip', size=100, digest='sha256:'+'a'*64,
                                browser_download_url='https://github.com/author/repo/releases/download/v1.0.0/alias.zip'))
        self.assertTrue(self.parse()['archive']['url'].endswith('app-example-1.0.0.zip'))

    def make_manifest_zip(self, version=2, caps=None, runtime=True):
        import json, hashlib
        buf = io.BytesIO()
        manifest = dict(manifestVersion=version, id='example', name='Example', version='1.0.0',
                        entry='index.js', minAppVersion='0.1050.9',
                        capabilities=['app/sessions.read'] if caps is None else caps)
        with zipfile.ZipFile(buf, 'w') as z:
            z.writestr('manifest.json', json.dumps(manifest))
            if runtime:
                z.writestr('index.js', '/* test only */')
        data = buf.getvalue()
        asset = dict(name='example.zip', size=len(data), digest='sha256:'+hashlib.sha256(data).hexdigest(),
                     browser_download_url='https://github.com/author/repo/releases/download/v1.0.0/example.zip')
        return data, asset

    def test_manifest_fallback(self):
        data, asset = self.make_manifest_zip()
        item = manifest_item(data, self.repo, 'v1.0.0', asset)
        self.assertEqual(item['permissions'], [{'capability':'app/sessions.read'}])
        self.assertEqual(item['publisher'], 'author')
        with patch('sync.fetch', return_value=data):
            found, errors, dup = sync_manifest_release(self.repo, 'v1.0.0', [asset], {}, set())
        self.assertIn(('app','example'), found)

    def test_manifest_legacy_not_published(self):
        data, asset = self.make_manifest_zip(version=1)
        with self.assertRaises(PackageUnavailable):
            manifest_item(data, self.repo, 'v1.0.0', asset)

    def test_manifest_missing_runtime(self):
        data, asset = self.make_manifest_zip(runtime=False)
        with self.assertRaises(ValueError):
            manifest_item(data, self.repo, 'v1.0.0', asset)

    def test_manifest_unknown_permissions(self):
        data, asset = self.make_manifest_zip(caps=['legacy'])
        with self.assertRaises(ValueError):
            manifest_item(data, self.repo, 'v1.0.0', asset)

    def make_other_zip(self, name, contents):
        import hashlib
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as z:
            for path, value in contents.items():
                z.writestr(path, value)
        data = buf.getvalue()
        asset = dict(name=name, size=len(data), digest='sha256:'+hashlib.sha256(data).hexdigest(),
                     browser_download_url='https://github.com/author/repo/releases/download/v1.0.0/'+name)
        return data, asset

    def test_manifest_multiple_platforms(self):
        data, asset = self.make_manifest_zip()
        # Two independently valid runtime archives with distinct bytes.
        import json
        other, variant = self.make_other_zip('other.zip', {
            'manifest.json': json.dumps(dict(manifestVersion=2, id='example', name='Example',
                version='1.0.0', entry='index.js', minAppVersion='0.1050.9', capabilities=['app/sessions.read'])),
            'index.js': '/* different platform */'})
        with patch('sync.fetch', side_effect=lambda url, size: other if url.endswith('other.zip') else data):
            with self.assertRaises(PackageUnavailable):
                sync_manifest_release(self.repo, 'v1.0.0', [asset, variant], {}, set())

    def test_companion_skill_does_not_block_app(self):
        data, asset = self.make_manifest_zip()
        skill, other = self.make_other_zip('skill.zip', {'router/SKILL.md': '---\nname: router\n---\nTest'})
        with patch('sync.fetch', side_effect=lambda url, size: skill if url.endswith('skill.zip') else data):
            found, errors, dup = sync_manifest_release(self.repo, 'v1.0.0', [asset, other], {}, set())
        self.assertIn(('app','example'), found)
        self.assertEqual(errors, [])

    def test_unknown_companion_still_blocks(self):
        data, asset = self.make_manifest_zip()
        other_data, other = self.make_other_zip('unknown.zip', {'README.md': 'Not a skill'})
        with patch('sync.fetch', side_effect=lambda url, size: other_data if url.endswith('unknown.zip') else data):
            with self.assertRaises(ValueError):
                sync_manifest_release(self.repo, 'v1.0.0', [asset, other], {}, set())

    def test_skill_cannot_hide_nested_manifest(self):
        data, asset = self.make_manifest_zip()
        other_data, other = self.make_other_zip('skill.zip', {'SKILL.md': 'Test', 'nested/manifest.json': '{}'})
        with patch('sync.fetch', side_effect=lambda url, size: other_data if url.endswith('skill.zip') else data):
            with self.assertRaises(ValueError):
                sync_manifest_release(self.repo, 'v1.0.0', [asset, other], {}, set())
