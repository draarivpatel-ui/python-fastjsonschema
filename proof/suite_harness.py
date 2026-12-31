import copy
import json
import os
import signal
import subprocess
import sys
from pathlib import Path
from urllib.parse import urldefrag, urlsplit, urlunsplit

ROOT = Path.cwd()
LATEST = Path('/tmp/fjs-suite-latest')
PINNED = Path('/tmp/fjs-suite-pinned')
PINNED_SHA = '9fc880bfb6d8ccd093bc82431f17d13681ffae8e'
REMOTES_BASE_URL = 'http://localhost:1234/'

def clone_suite(path, ref):
    if path.exists():
        subprocess.run(['rm', '-rf', str(path)], check=True)
    subprocess.run(['git', 'init', '-q', str(path)], check=True)
    subprocess.run(['git', '-C', str(path), 'remote', 'add', 'origin', 'https://github.com/json-schema-org/JSON-Schema-Test-Suite.git'], check=True)
    subprocess.run(['git', '-C', str(path), 'fetch', '-q', '--depth', '1', 'origin', ref], check=True)
    subprocess.run(['git', '-C', str(path), 'checkout', '-q', '--detach', 'FETCH_HEAD'], check=True)

sys.path.insert(0, str(ROOT))
import fastjsonschema
from fastjsonschema import compile as fjs_compile
from fastjsonschema.exceptions import JsonSchemaDefinitionException, JsonSchemaValueException, JsonSchemaValuesException

DRAFTS = {
    'draft4': (4, 'http://json-schema.org/draft-04/schema'),
    'draft6': (6, 'http://json-schema.org/draft-06/schema'),
    'draft7': (7, 'http://json-schema.org/draft-07/schema'),
}

def normalize_lookup_uri(uri):
    parts = urlsplit(uri)
    if parts.scheme == 'https' and parts.netloc == 'localhost:1234':
        return urlunsplit(parts._replace(scheme='http'))
    return uri

def metaschemas():
    metas = {}
    meta_dir = ROOT / 'tests' / 'json_schema' / 'metaschemas'
    if meta_dir.is_dir():
        for path in sorted(meta_dir.rglob('*.json')):
            schema = json.loads(path.read_text(encoding='utf-8'))
            for key in ('$id', 'id'):
                val = schema.get(key)
                if isinstance(val, str):
                    uri, _ = urldefrag(val)
                    metas[uri] = schema
                    if uri.startswith('https://json-schema.org/'):
                        metas['http://' + uri[len('https://'):]] = schema
                    elif uri.startswith('http://json-schema.org/'):
                        metas['https://' + uri[len('http://'):]] = schema
    return metas

METAS = metaschemas()

def build_legacy_handlers(suite_root):
    remotes = {}
    remotes_dir = suite_root / 'remotes'
    if remotes_dir.is_dir():
        for path in sorted(remotes_dir.rglob('*.json')):
            rel = path.relative_to(remotes_dir).as_posix()
            try:
                remotes[REMOTES_BASE_URL + rel] = json.loads(path.read_text(encoding='utf-8'))
            except Exception:
                pass
    def handler(uri):
        lookup = normalize_lookup_uri(uri)
        if lookup in remotes:
            return remotes[lookup]
        if lookup in METAS:
            return METAS[lookup]
        raise JsonSchemaDefinitionException('Unknown remote URI: ' + uri)
    return {'http': handler, 'https': handler}

def build_case_handlers(external):
    external = external or {}
    def handler(uri):
        lookup = normalize_lookup_uri(uri)
        if lookup in external:
            return external[lookup]
        if uri in external:
            return external[uri]
        if lookup in METAS:
            return METAS[lookup]
        raise JsonSchemaDefinitionException('Unknown remote URI: ' + uri)
    return {'http': handler, 'https': handler}

class Timeout(Exception):
    pass

def alarm_handler(signum, frame):
    raise Timeout()

def outcome(schema, data, schema_version, handlers):
    schema = copy.deepcopy(schema)
    if isinstance(schema, dict):
        schema.setdefault('$schema', schema_version)
    signal.signal(signal.SIGALRM, alarm_handler)
    signal.alarm(3)
    try:
        try:
            validator = fjs_compile(schema, handlers=handlers, fast_fail=True)
        except Timeout:
            return {'result': 'timeout', 'stage': 'compile'}
        except Exception as exc:
            return {'result': 'compile_error', 'stage': 'compile', 'error': type(exc).__name__, 'message': str(exc)[:220]}
        try:
            validator(copy.deepcopy(data))
            return {'result': 'valid', 'stage': 'validate'}
        except (JsonSchemaValueException, JsonSchemaValuesException) as exc:
            return {'result': 'invalid', 'stage': 'validate', 'error': type(exc).__name__, 'message': str(exc)[:220]}
        except Timeout:
            return {'result': 'timeout', 'stage': 'validate'}
        except Exception as exc:
            return {'result': 'validation_error', 'stage': 'validate', 'error': type(exc).__name__, 'message': str(exc)[:220]}
    finally:
        signal.alarm(0)

def clean_row(row):
    return {k: row.get(k) for k in ('draft','file','optional','group','test','expected','result','stage','error','message','compatibility','tags')}

def fingerprint(row):
    return json.dumps([row['draft'], row['schema'], row['data'], row['expected']], sort_keys=True, separators=(',', ':'), ensure_ascii=False)

def iter_legacy_suite(suite_root, draft_dir):
    base = suite_root / 'tests' / draft_dir
    if not base.is_dir():
        return
    for path in sorted(base.rglob('*.json')):
        rel = path.relative_to(base).as_posix()
        optional = rel.startswith('optional/')
        try:
            groups = json.loads(path.read_text(encoding='utf-8'))
        except Exception:
            continue
        for group in groups:
            for test in group.get('tests', []):
                yield {
                    'file': rel, 'optional': optional, 'group': group.get('description', ''),
                    'test': test.get('description', ''), 'schema': group.get('schema'),
                    'data': test.get('data'), 'expected': bool(test.get('valid')),
                    'externalSchemas': None, 'compatibility': None, 'tags': [],
                }

def compatible(compatibility, version):
    if compatibility in (None, ''):
        return True
    text = str(compatibility).replace(' ', '')
    result = True
    for part in text.split(','):
        if part.startswith('<='):
            op, num = '<=', int(part[2:])
        elif part.startswith('='):
            op, num = '=', int(part[1:])
        else:
            op, num = '', int(part)
        if op == '':
            result = version >= num
        elif op == '<=':
            result = version <= num
        else:
            result = version == num
        if version <= num:
            break
    return result

def iter_current_suite(suite_root, draft_key):
    version_num, _ = DRAFTS[draft_key]
    base = suite_root / 'validation' / 'tests'
    if not base.is_dir():
        return
    for path in sorted(base.rglob('*.json')):
        rel = path.relative_to(base).as_posix()
        optional = rel.startswith('optional/')
        if rel.startswith('proposals/'):
            continue
        try:
            doc = json.loads(path.read_text(encoding='utf-8'))
        except Exception:
            continue
        for group in doc.get('tests', []):
            comp = group.get('compatibility')
            if not compatible(comp, version_num):
                continue
            for test in group.get('tests', []):
                yield {
                    'file': rel, 'optional': optional, 'group': group.get('description', ''),
                    'test': test.get('description', ''), 'schema': group.get('schema'),
                    'data': test.get('data'), 'expected': bool(test.get('valid')),
                    'externalSchemas': group.get('externalSchemas'),
                    'compatibility': comp, 'tags': group.get('tags', []),
                }

def run_rows(cases, draft_key):
    version_num, schema_version = DRAFTS[draft_key]
    rows = []
    for case in cases:
        if case.get('externalSchemas') is not None:
            handlers = build_case_handlers(case.get('externalSchemas'))
        else:
            handlers = build_case_handlers({})
        out = outcome(case['schema'], case['data'], schema_version, handlers)
        row = {k: case.get(k) for k in ('file','optional','group','test','schema','data','expected','compatibility','tags')}
        row['draft'] = draft_key
        row.update(out)
        row['correct_valid_invalid'] = (
            (out['result'] == 'valid' and case['expected']) or
            (out['result'] == 'invalid' and not case['expected'])
        )
        rows.append(row)
    return rows

print('preparing suites', flush=True)
clone_suite(LATEST, 'main')
clone_suite(PINNED, PINNED_SHA)
latest_commit = subprocess.check_output(['git', '-C', str(LATEST), 'rev-parse', 'HEAD'], text=True).strip()
pinned_commit = subprocess.check_output(['git', '-C', str(PINNED), 'rev-parse', 'HEAD'], text=True).strip()
print('latest commit', latest_commit)
print('pinned commit', pinned_commit)

latest = []
pinned = []
legacy_handlers = build_legacy_handlers(PINNED)
for draft_key in DRAFTS:
    latest.extend(run_rows(list(iter_current_suite(LATEST, draft_key) or []), draft_key))
    # Legacy pinned uses its remotes, not per-case external schemas.
    prow = []
    for case in iter_legacy_suite(PINNED, draft_key) or []:
        out = outcome(case['schema'], case['data'], DRAFTS[draft_key][1], legacy_handlers)
        row = {k: case.get(k) for k in ('file','optional','group','test','schema','data','expected','compatibility','tags')}
        row['draft'] = draft_key
        row.update(out)
        row['correct_valid_invalid'] = (
            (out['result'] == 'valid' and case['expected']) or
            (out['result'] == 'invalid' and not case['expected'])
        )
        prow.append(row)
    pinned.extend(prow)

pinned_fp = {fingerprint(r) for r in pinned}
for r in latest:
    r['same_case_in_pinned'] = fingerprint(r) in pinned_fp

out = {'latest_commit': latest_commit, 'pinned_commit': pinned_commit, 'latest': latest, 'pinned': pinned}
out_path = Path(os.environ.get('FLEET_OUT', '/tmp')) / 'suite-results2.json'
out_path.write_text(json.dumps(out, indent=2, sort_keys=True, ensure_ascii=False), encoding='utf-8')

for label, rows in [('pinned', pinned), ('latest', latest)]:
    print('\n==', label, '==')
    print('cases', len(rows), 'wrong_clean', sum(not r['correct_valid_invalid'] for r in rows), 'compile_errors', sum(r['result'] == 'compile_error' for r in rows), 'validation_errors', sum(r['result'] == 'validation_error' for r in rows), 'timeouts', sum(r['result'] == 'timeout' for r in rows))
    for draft in DRAFTS:
        ds = [r for r in rows if r['draft'] == draft]
        print(draft, 'cases', len(ds), 'wrong_clean', sum(not r['correct_valid_invalid'] for r in ds), 'compile_errors', sum(r['result'] == 'compile_error' for r in ds), 'validation_errors', sum(r['result'] == 'validation_error' for r in ds), 'timeouts', sum(r['result'] == 'timeout' for r in ds), 'optional_wrong', sum((not r['correct_valid_invalid']) and r['optional'] for r in ds), 'required_wrong', sum((not r['correct_valid_invalid']) and not r['optional'] for r in ds))

new_wrong = [r for r in latest if not r['same_case_in_pinned'] and not r['correct_valid_invalid']]
print('\nlatest cases not byte-identical in pinned', sum(not r['same_case_in_pinned'] for r in latest), 'wrong among them', len(new_wrong))
print('\nREQUIRED WRONG IN LATEST')
for r in [r for r in latest if not r['optional'] and not r['correct_valid_invalid']][:160]:
    print(json.dumps(clean_row(r), ensure_ascii=False))
print('\nNEW OR CHANGED WRONG IN LATEST')
for r in new_wrong[:160]:
    print(json.dumps(clean_row(r), ensure_ascii=False))
print('\nOPTIONAL WRONG IN LATEST SUMMARY')
import collections
for k, c in collections.Counter((r['draft'], r['file']) for r in latest if r['optional'] and not r['correct_valid_invalid']).most_common():
    print(c, k)
