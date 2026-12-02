"""Discover and validate community Hana v2 packages without executing extensions."""
import datetime as dt
import hashlib
import io
import stat
import zipfile
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit, quote, unquote
from urllib.request import Request, urlopen
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parent
KINDS = {'app', 'skill', 'recipe', 'connector', 'role', 'bundle', 'sticker-pack'}
REPO_RE = re.compile(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z')
ID_RE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z')
VER_RE = re.compile(r'(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:\+[A-Za-z0-9.-]+)?\Z')
MAX_ZIP = 100 * 1024 * 1024
OFFICIAL = 'https://raw.githubusercontent.com/liliMozi/hana-marketplace/main/index.v2.json'


def fetch(url, limit, api=False):
    parsed = urlsplit(url)
    allowed = {'api.github.com'} if api else {'github.com', 'raw.githubusercontent.com'}
    if parsed.scheme != 'https' or parsed.netloc not in allowed:
        raise ValueError('Unexpected download host')
    headers = {'User-Agent': 'hana-community-market'}
    if api:
        headers['Accept'] = 'application/vnd.github+json'
        if os.getenv('GH_TOKEN'):
            headers['Authorization'] = 'Bearer ' + os.environ['GH_TOKEN']
    with urlopen(Request(url, headers=headers), timeout=90) as response:
        data = response.read(limit + 1)
        if len(data) > limit:
            raise ValueError('Download exceeds size limit')
        return data


def get_json(url, limit=8 * 1024 * 1024, api=False):
    return json.loads(fetch(url, limit, api))


def asset_url(repo, tag, asset):
    url = asset['browser_download_url']
    parsed = urlsplit(url)
    parts = [unquote(p) for p in parsed.path.split('/')]
    expected = ['', *repo.split('/'), 'releases', 'download', tag, asset['name']]
    if (parsed.scheme != 'https' or parsed.netloc != 'github.com'
            or parsed.query or parsed.fragment or len(parts) != len(expected)
            or [p.casefold() for p in parts[1:3]] != [p.casefold() for p in expected[1:3]]
            or parts[3:] != expected[3:]
            or any('/' in p or '\\' in p or p in {'.', '..'} for p in parts[1:])):
        raise ValueError('Release asset URL mismatch')
    return url


def parse_entry(entry, repo, tag, assets, entry_name):
    kind, ident, version = (entry[k] for k in ('kind', 'id', 'version'))
    if kind not in KINDS or not ID_RE.fullmatch(ident) or not VER_RE.fullmatch(version):
        raise ValueError('Unsupported kind, id or version')
    if not all(isinstance(entry.get(k), str) and entry[k].strip() for k in ('name', 'publisher')):
        raise ValueError('Missing name or publisher')
    prefix = f'{kind}-{ident}'
    expected = f'{prefix}.entry.json' if kind in {'skill', 'recipe'} else f'{prefix}-{version}.entry.json'
    if entry_name != expected:
        raise ValueError('Entry filename mismatch')
    archive = entry['archive']
    sha, size = archive['sha256'], archive['size']
    if not isinstance(sha, str) or not re.fullmatch('[a-f0-9]{64}', sha):
        raise ValueError('Invalid SHA-256')
    if type(size) is not int or not 0 < size <= MAX_ZIP or archive.get('format', 'zip') != 'zip':
        raise ValueError('Invalid ZIP size/format')
    # Release filenames are not authoritative; match size and GitHub digest.
    # Legacy releases without a digest must still have one unambiguous ZIP
    # and pass a downloaded SHA-256 check below.
    candidates = [a for a in assets if a['name'].lower().endswith('.zip') and a['size'] == size]
    exact = [a for a in candidates if a.get('digest') == 'sha256:' + sha]
    if exact:
        # Identical SHA-256 and size means these are byte-for-byte aliases.
        candidates = sorted(exact, key=lambda a: (a['name'] != f'{prefix}-{version}.zip', a['name']))[:1]
    else:
        candidates = [a for a in candidates if not a.get('digest')]
    if len(candidates) != 1:
        raise ValueError('Matching ZIP absent or ambiguous (size/SHA-256)')
    url = asset_url(repo, tag, candidates[0])
    fields = ('kind', 'id', 'name', 'publisher', 'description', 'version', 'permissions', 'compatibility')
    result = {k: entry[k] for k in fields if k in entry}
    if 'permissions' in result and (not isinstance(result['permissions'], list)
            or any(not isinstance(p, dict) or not isinstance(p.get('capability'), str)
                   or not p['capability'].strip() for p in result['permissions'])):
        raise ValueError('Invalid permissions')
    if 'compatibility' in result and not isinstance(result['compatibility'], dict):
        raise ValueError('Invalid compatibility')
    icon = entry.get('icon')
    if isinstance(icon, str) and re.match(r'data:image/(png|jpeg|webp|gif);base64,', icon) and len(icon) < 512 * 1024:
        result['icon'] = icon
    if isinstance(entry.get('readme'), str) and len(entry['readme']) < 256 * 1024:
        result['readme'] = entry['readme']
    result.update(archive={'url': url, 'sha256': sha, 'size': size, 'format': 'zip'}, repository='https://github.com/' + repo)
    return result


def check_zip(data):
    # Never extract or execute an untrusted package.
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        members = z.infolist()
        if not members or len(members) > 50000 or sum(m.file_size for m in members) > 1024**3:
            raise ValueError('ZIP entry count or expanded size exceeds limit')
        names = set()
        for m in members:
            name = m.filename
            parts = name.rstrip('/').split('/')
            if (not name or name.startswith('/') or '\\' in name
                    or any(p in {'', '.', '..'} or ':' in p for p in parts)
                    or stat.S_ISLNK(m.external_attr >> 16) or m.flag_bits & 1):
                raise ValueError(f'Unsafe ZIP path, symlink or encrypted member: {name[:180]!r}')
            normalized = name.rstrip('/').casefold()
            if normalized in names:
                raise ValueError('Duplicate ZIP path')
            names.add(normalized)
        if not any(not m.is_dir() for m in members):
            raise ValueError('ZIP has no files')


def key(item):
    return item['kind'], item['id']


def check_transition(old, new):
    if not old:
        return
    if old['repository'].casefold() != new['repository'].casefold() or old['publisher'] != new['publisher']:
        raise ValueError('Publisher or repository changed; review required')
    old_v = tuple(map(int, old['version'].split('+')[0].split('.')))
    new_v = tuple(map(int, new['version'].split('+')[0].split('.')))
    if new_v < old_v or (new['version'] == old['version'] and old['archive']['sha256'] != new['archive']['sha256']):
        raise ValueError('Version downgrade or replacement; review required')
    if old.get('permissions', []) != new.get('permissions', []):
        raise ValueError('Permission declaration changed; review required')


class PackageUnavailable(ValueError):
    def __init__(self, message, details=None):
        super().__init__(message)
        self.details = details or {}


def source_info(repo):
    try:
        files = get_json(f'https://api.github.com/repos/{repo}/contents', api=True)
        names = {f['name'] for f in files if isinstance(f, dict)}
        return {'source_indicators': sorted(names & {'manifest.json', 'package.json', 'SKILL.md', 'README.md', 'src', 'app', 'plugins'}),
                'repository_url': 'https://github.com/' + repo}
    except Exception:
        return {'repository_url': 'https://github.com/' + repo}


def manifest_item(data, repo, tag, asset):
    check_zip(data)
    size = asset['size']
    sha = hashlib.sha256(data).hexdigest()
    if len(data) != size or (asset.get('digest') and asset['digest'] != 'sha256:' + sha):
        raise ValueError('Release ZIP SHA-256 or size mismatch')
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        try:
            info = z.getinfo('manifest.json')
        except KeyError:
            raise ValueError('No root manifest.json; not a confirmed installable App ZIP')
        if info.file_size > 1024 * 1024:
            raise ValueError('Manifest exceeds size limit')
        m = json.loads(z.read(info))
        if not isinstance(m, dict):
            raise ValueError('Invalid manifest')
        details = {'manifest_version': m.get('manifestVersion', 1),
                   'manifest_id': m.get('id'), 'manifest_name': m.get('name'),
                   'manifest_release_version': m.get('version'), 'release_url': asset_url(repo, tag, asset)}
        if m.get('manifestVersion') != 2:
            raise PackageUnavailable('Legacy manifest v1; v2 market compatibility not established', details)
        ident, version, name = (m.get(k) for k in ('id', 'version', 'name'))
        if not isinstance(ident, str) or not ID_RE.fullmatch(ident) or not isinstance(version, str) or not VER_RE.fullmatch(version):
            raise ValueError('Invalid manifest identity/version')
        if not isinstance(name, str) or not name.strip():
            raise ValueError('Invalid manifest name')
        # Verify the built runtime entry exists; never execute it.
        entry = m.get('entry')
        if (not isinstance(entry, str) or not entry.endswith(('.js', '.mjs', '.cjs'))
                or entry not in z.namelist() or z.getinfo(entry).is_dir()):
            raise ValueError('Missing compiled App runtime entry')
        caps = m.get('capabilities')
        if not isinstance(caps, list) or any(not isinstance(c, str) or not re.fullmatch(r'app/[A-Za-z0-9._-]+', c) for c in caps):
            raise ValueError('Unknown capability declaration format')
        min_version = m.get('minAppVersion')
        if not isinstance(min_version, str) or not re.fullmatch(r'\d+\.\d+\.\d+(?:[-+][A-Za-z0-9.-]+)?', min_version):
            raise ValueError('Missing/invalid minimum Hana version')
        # Preserve all declared permissions; use repository owner as publisher
        # for packages without author-produced marketplace metadata.
        desc = m.get('description', '')
        return {'kind': 'app', 'id': ident, 'version': version, 'name': name,
                'publisher': repo.split('/')[0], 'description': desc if isinstance(desc, str) else '',
                'permissions': [{'capability': c} for c in dict.fromkeys(caps)],
                'compatibility': {'minAppVersion': min_version},
                'archive': {'url': asset_url(repo, tag, asset), 'sha256': sha, 'size': size, 'format': 'zip'},
                'repository': 'https://github.com/' + repo}


def sync_manifest_release(repo, tag, assets, previous, official):
    zips = [a for a in assets if a['name'].lower().endswith('.zip') and type(a['size']) is int and 0 < a['size'] <= MAX_ZIP]
    if not zips:
        raise PackageUnavailable('No installable Release ZIP; source inspection only', source_info(repo))
    # A release can contain an App and a companion Skill. Inspect distinct
    # packages rather than relying on filenames. Only ignore a confirmed Skill;
    # any unknown or invalid additional ZIP remains a blocker.
    unique = {}
    for asset in sorted(zips, key=lambda a: a['name']):
        digest = asset.get('digest')
        alias = (digest, asset['size']) if digest and re.fullmatch(r'sha256:[a-f0-9]{64}', digest) else (asset['name'],)
        unique.setdefault(alias, asset)
    candidates = []
    for asset in unique.values():
        url = asset_url(repo, tag, asset)
        cached = next((i for i in previous.values() if i['repository'].casefold() == ('https://github.com/' + repo).casefold()
                       and i['archive']['url'] == url and i['archive']['size'] == asset['size']
                       and asset.get('digest') == 'sha256:' + i['archive']['sha256']), None)
        if cached:
            candidates.append(cached)
            continue
        data = fetch(url, asset['size'])
        try:
            candidates.append(manifest_item(data, repo, tag, asset))
        except ValueError as exc:
            if len(unique) > 1 and str(exc) == 'No root manifest.json; not a confirmed installable App ZIP':
                # manifest_item already checked the digest, size and ZIP paths.
                with zipfile.ZipFile(io.BytesIO(data)) as z:
                    names = [m.filename for m in z.infolist() if not m.is_dir()]
                    skills = [n for n in names if re.fullmatch(r'(?:[^/]+/)?SKILL\.md', n)]
                    if len(skills) == 1 and not any(n.rsplit('/', 1)[-1].casefold() == 'manifest.json' for n in names):
                        continue
            raise
    if len(candidates) != 1:
        raise PackageUnavailable('Multiple distinct ZIP variants or no unique App; manual selection required',
                                 {'release_assets': [asset_url(repo, tag, a) for a in zips]})
    item = candidates[0]
    k = key(item)
    if k in official:
        return {}, [], ['/'.join(k)]
    check_transition(previous.get(k), item)
    return {k: item}, [], []


def sync_repo(repo, previous, official):
    try:
        release = get_json(f'https://api.github.com/repos/{repo}/releases/latest', api=True)
    except HTTPError as exc:
        if exc.code == 404:
            raise PackageUnavailable('No stable Release; source inspection only', source_info(repo)) from exc
        raise
    if release['draft'] or release['prerelease']:
        raise ValueError('Not a stable release')
    tag = release['tag_name']
    if not re.fullmatch(r'[A-Za-z0-9._+-]+', tag):
        raise ValueError('Unsupported release tag')
    assets = release['assets']
    entries = [a for a in assets if a['name'].endswith('.entry.json')]
    if not entries:
        return sync_manifest_release(repo, tag, assets, previous, official)
    found, errors, duplicates = {}, [], []
    for asset in entries:
        try:
            entry = get_json(asset_url(repo, tag, asset), limit=4 * 1024 * 1024)
            item = parse_entry(entry, repo, tag, assets, asset['name'])
            k = key(item)
            if k in official:
                duplicates.append('/'.join(k))
                continue
            check_transition(previous.get(k), item)
            if k in found:
                raise ValueError('Duplicate entry')
            old = previous.get(k)
            if old != item:
                data = fetch(item['archive']['url'], item['archive']['size'])
                if len(data) != item['archive']['size'] or hashlib.sha256(data).hexdigest() != item['archive']['sha256']:
                    raise ValueError('ZIP SHA-256 or size mismatch')
                check_zip(data)
            found[k] = item
        except Exception as exc:
            errors.append({'asset': asset['name'], 'error': str(exc)})
            print(f'{repo}/{asset["name"]}: {exc}', file=sys.stderr)
    return found, errors, duplicates


def write_json(path, value):
    content = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + '\n'
    temp = path.with_suffix(path.suffix + '.tmp')
    temp.write_text(content, encoding='utf-8')
    temp.replace(path)


def discover_repos(previous_report):
    # Keep previously seen repositories if GitHub search is temporarily unavailable.
    candidates = {}
    def add(repo):
        if isinstance(repo, str) and REPO_RE.fullmatch(repo):
            candidates.setdefault(repo.casefold(), repo)
    for repo in previous_report.get('discovered_unapproved', []):
        add(repo)
    for row in previous_report.get('repositories', []):
        add(row.get('repository'))
    queries = [(f'topic:{topic}', 10) for topic in ('hana-app', 'oh-apps', 'oh-plugin', 'hana-plugin', 'openhanako-plugin', 'hanaagent-plugin')]
    queries += [(q, 2) for q in ('HanaAgent extension in:name,description', 'HanaAgent plugin in:name,description',
                                  'openhanako app in:name,description', 'openhanako plugin in:name,description')]
    for query, pages in queries:
        try:
            for page in range(1, pages + 1):
                d = get_json('https://api.github.com/search/repositories?q='
                             + quote(f'{query} fork:false archived:false')
                             + f'&per_page=100&page={page}', api=True)
                for row in d['items']:
                    add(row['full_name'])
                if len(d['items']) < 100:
                    break
        except Exception as exc:
            print(f'Discovery {query}: {exc}', file=sys.stderr)
    return candidates


def main():
    config = json.loads((ROOT / 'repositories.json').read_text(encoding='utf-8'))
    repos = config['repositories']
    blocked = config.get('blocked_repositories', [])
    if not all(isinstance(r, str) and REPO_RE.fullmatch(r) for r in repos + blocked):
        raise ValueError('Invalid repository configuration')
    seeds = {r.casefold(): r for r in repos}
    if len(seeds) != len(repos):
        raise ValueError('Duplicate configured repository')
    blocked = {r.casefold() for r in blocked}
    official_index = get_json(OFFICIAL, limit=40*1024*1024)
    if official_index.get('schemaVersion') != 2 or not isinstance(official_index.get('items'), list):
        raise ValueError('Unexpected official index')
    official = {key(i) for i in official_index['items']}
    index_file = ROOT / 'index.v2.json'
    index = json.loads(index_file.read_text(encoding='utf-8'))
    cache_file = ROOT / 'verified.v2.json'
    cache = json.loads(cache_file.read_text(encoding='utf-8')) if cache_file.exists() else index['items']
    report_file = ROOT / 'discovery.json'
    previous_report = json.loads(report_file.read_text(encoding='utf-8')) if report_file.exists() else {}
    candidates = discover_repos(previous_report)
    # Explicit seeds take precedence, while newly discovered repositories
    # enter the same validation pipeline instead of a manual whitelist queue.
    all_repos = dict(seeds)
    all_repos.update({k: candidates[k] for k in sorted(candidates) if k not in seeds})
    all_repos = {k: v for k, v in all_repos.items() if k not in blocked}
    current = {key(i): i for i in cache if i['repository'].removeprefix('https://github.com/').casefold() in all_repos}
    status, pending = [], []
    for canonical, repo in all_repos.items():
        row = {'repository': repo, 'source': 'configured' if canonical in seeds else 'discovered'}
        try:
            found, errors, duplicates = sync_repo(repo, current, official)
            current.update(found)
            row.update(validated_entries=len(found), errors=errors, also_in_global=duplicates)
            row['status'] = ('partial' if found else 'blocked') if errors else ('published' if found else 'official_only')
            if errors:
                pending.append(repo)
        except Exception as exc:
            row.update(status='blocked', error=str(exc))
            if isinstance(exc, PackageUnavailable):
                row.update(exc.details)
            pending.append(repo)
            print(f'{repo}: {exc}', file=sys.stderr)
        status.append(row)
    items = sorted(current.values(), key=key)
    write_json(report_file, {'repositories': status, 'discovered_unapproved': sorted(pending, key=str.casefold),
                             'official_comparison_available': True, 'review_mode': 'automatic_package_validation',
                             'blocked_repositories': sorted(blocked)})
    write_json(cache_file, items)
    public_items = [i for i in items if key(i) not in official]
    if public_items != index['items']:
        index['items'] = public_items
        index['publishedAt'] = dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')
        write_json(index_file, index)
    print(f'{len(public_items)} validated packages outside Global; inspect discovery.json for skipped packages')


if __name__ == '__main__':
    main()
