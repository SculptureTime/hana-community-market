"""Build a curated Hana v2 catalog without executing extensions."""
import datetime as dt
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit, quote
from urllib.request import Request, urlopen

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
    expected = f'https://github.com/{repo}/releases/download/{quote(tag, safe="._-+")}/{quote(asset["name"], safe="._-+")}'
    url = asset['browser_download_url']
    if url != expected:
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
    if kind in {'skill', 'recipe'}:
        candidates = [a for a in assets if a['name'].startswith(prefix + '-') and a['name'].endswith('.zip') and a['size'] == size]
    else:
        candidates = [a for a in assets if a['name'] in {f'{prefix}-{version}.zip', f'{ident}-{version}.zip'} and a['size'] == size]
    if len(candidates) != 1:
        raise ValueError('Matching ZIP not unique')
    url = asset_url(repo, tag, candidates[0])
    fields = ('kind', 'id', 'name', 'publisher', 'description', 'version', 'permissions', 'compatibility')
    result = {k: entry[k] for k in fields if k in entry}
    if 'permissions' in result and not isinstance(result['permissions'], list):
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


def sync_repo(repo, previous, official):
    release = get_json(f'https://api.github.com/repos/{repo}/releases/latest', api=True)
    if release['draft'] or release['prerelease']:
        raise ValueError('Not a stable release')
    tag = release['tag_name']
    if not re.fullmatch(r'[A-Za-z0-9._+-]+', tag):
        raise ValueError('Unsupported release tag')
    assets = release['assets']
    entries = [a for a in assets if a['name'].endswith('.entry.json')]
    if not entries:
        raise ValueError('No official-packer entry file')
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


def main():
    repos = json.loads((ROOT / 'repositories.json').read_text(encoding='utf-8'))['repositories']
    if len(set(r.casefold() for r in repos)) != len(repos) or not all(REPO_RE.fullmatch(r) for r in repos):
        raise ValueError('Invalid repository allowlist')
    official_index = get_json(OFFICIAL, limit=40*1024*1024)
    if official_index.get('schemaVersion') != 2 or not isinstance(official_index.get('items'), list):
        raise ValueError('Unexpected official index')
    official = {key(i) for i in official_index['items']}
    index_file = ROOT / 'index.v2.json'
    index = json.loads(index_file.read_text(encoding='utf-8'))
    cache_file = ROOT / 'verified.v2.json'
    cache = json.loads(cache_file.read_text(encoding='utf-8')) if cache_file.exists() else index['items']
    current = {key(i): i for i in cache if i['repository'].removeprefix('https://github.com/').casefold() in {r.casefold() for r in repos}}
    status = []
    for repo in repos:
        try:
            found, errors, duplicates = sync_repo(repo, current, official)
            current.update(found)
            status.append({'repository': repo, 'validated_entries': len(found), 'errors': errors, 'also_in_global': duplicates})
        except Exception as exc:
            status.append({'repository': repo, 'error': str(exc)})
            print(f'{repo}: {exc}', file=sys.stderr)
    candidates = set()
    for topic in ('hana-app', 'oh-apps', 'oh-plugin'):
        try:
            d = get_json('https://api.github.com/search/repositories?q=' + quote(f'topic:{topic} fork:false archived:false') + '&per_page=100', api=True)
            candidates.update(r['full_name'] for r in d['items'] if REPO_RE.fullmatch(r['full_name']))
        except Exception as exc:
            print(f'Discovery {topic}: {exc}', file=sys.stderr)
    items = sorted(current.values(), key=key)
    write_json(ROOT / 'discovery.json', {'repositories': status, 'discovered_unapproved': sorted(candidates - set(repos), key=str.casefold), 'official_comparison_available': True})
    write_json(cache_file, items)
    public_items = [i for i in items if key(i) not in official]
    if public_items != index['items']:
        index['items'] = public_items
        index['publishedAt'] = dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')
        write_json(index_file, index)
    print(f'{len(public_items)} verified packages outside Global; inspect discovery.json for skipped packages')


if __name__ == '__main__':
    main()
