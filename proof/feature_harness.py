import copy
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path.cwd()
sys.path.insert(0, str(ROOT))
import fastjsonschema
from fastjsonschema import compile as fjs_compile, compile_to_code
from fastjsonschema.exceptions import JsonSchemaException


def call_validator(kind, schema, data, formats=None, handlers=None, **options):
    try:
        if kind == 'compile':
            validator = fjs_compile(copy.deepcopy(schema), handlers=handlers or {}, formats=formats or {}, **options)
            return True, validator(copy.deepcopy(data)), None
        code = compile_to_code(copy.deepcopy(schema), handlers=handlers or {}, formats=formats or {}, **options)
        ns = {}
        exec(code, ns)
        validator = ns.get('validate') or next((v for k, v in ns.items() if k.startswith('validate') and callable(v)), None)
        if validator is None:
            return False, None, 'no validate function'
        if formats:
            return True, validator(copy.deepcopy(data), formats), None
        return True, validator(copy.deepcopy(data)), None
    except JsonSchemaException as exc:
        return False, None, 'validation:' + type(exc).__name__
    except Exception as exc:
        return False, None, 'error:' + type(exc).__name__ + ':' + str(exc)[:120]


def bool_result(kind, schema, data, **kw):
    ok, value, error = call_validator(kind, schema, data, **kw)
    return ok, error if error else 'valid', value


def compare_case(name, schema, data, formats=None, handlers=None, **options):
    rows = []
    for detailed in (True, False):
        for fast_fail in (True, False):
            pair = []
            for kind in ('compile', 'code'):
                ok, msg, value = bool_result(kind, schema, data, formats=formats, handlers=handlers, detailed_exceptions=detailed, fast_fail=fast_fail, **options)
                pair.append((ok, msg, value))
            rows.append({'detailed': detailed, 'fast_fail': fast_fail, 'compile': pair[0][:2], 'code': pair[1][:2], 'same_validity': pair[0][0] == pair[1][0], 'compile_value': pair[0][2], 'code_value': pair[1][2]})
    return {'name': name, 'rows': rows, 'all_same': all(r['same_validity'] for r in rows)}


def main():
    remote_file = Path('/tmp/fjs-remote-schema.json')
    remote_file.write_text(json.dumps({
        '$id': 'https://schemas.example.test/person.json',
        'definitions': {
            'name': {'type': 'string', 'minLength': 1},
            'age': {'type': 'integer', 'minimum': 0},
        },
    }))
    file_uri = 'file://' + str(remote_file)
    def file_handler(uri):
        if uri != file_uri:
            raise ValueError('unexpected uri')
        return json.loads(remote_file.read_text())
    def https_handler(uri):
        if uri == 'https://schemas.example.test/person.json':
            return json.loads(remote_file.read_text())
        raise ValueError('unexpected uri')

    cases = []
    cases.append(compare_case(
        'local pointer ref',
        {'type': 'object', 'definitions': {'age': {'type': 'integer', 'minimum': 0}}, 'properties': {'age': {'$ref': '#/definitions/age'}}},
        {'age': 4},
    ))
    cases.append(compare_case(
        'id and plain fragment ref',
        {'$id': 'https://schemas.example.test/root.json', 'definitions': {'age': {'$id': '#age', 'type': 'integer', 'minimum': 0}}, 'properties': {'age': {'$ref': '#age'}}},
        {'age': 4},
    ))
    cases.append(compare_case(
        'relative id ref',
        {'$id': 'https://schemas.example.test/root.json', 'definitions': {'age': {'$id': 'age.json', 'type': 'integer', 'minimum': 0}}, 'properties': {'age': {'$ref': 'age.json'}}},
        {'age': 4},
    ))
    cases.append(compare_case(
        'handler https file content ref',
        {'$ref': 'https://schemas.example.test/person.json#/definitions/name'},
        'Alice', handlers={'https': https_handler},
    ))
    cases.append(compare_case(
        'handler file uri ref',
        {'$ref': file_uri + '#/definitions/name'},
        'Alice', handlers={'file': file_handler},
    ))
    cases.append(compare_case(
        'custom format regex',
        {'type': 'string', 'format': 'package-name'},
        'ordinary-package', formats={'package-name': r'^[a-z0-9][a-z0-9-]*$'},
    ))
    cases.append(compare_case(
        'custom format callback',
        {'type': 'string', 'format': 'even-text'},
        'aa', formats={'even-text': lambda value: isinstance(value, str) and len(value) % 2 == 0},
    ))
    cases.append(compare_case(
        'format assertion off',
        {'type': 'string', 'format': 'email'},
        'not an email', use_formats=False,
    ))
    cases.append(compare_case(
        'default fills object',
        {'type': 'object', 'properties': {'enabled': {'type': 'boolean', 'default': True}, 'count': {'type': 'integer', 'default': 1}}, 'additionalProperties': False},
        {},
    ))
    cases.append(compare_case(
        'default off object',
        {'type': 'object', 'properties': {'enabled': {'type': 'boolean', 'default': True}, 'count': {'type': 'integer', 'default': 1}}, 'additionalProperties': False},
        {}, use_default=False,
    ))
    cases.append(compare_case(
        'escaped key and enum',
        {'type': 'object', 'properties': {'a{b}\\100%"': {'type': 'string', 'enum': ['v{b}\\100%"']}}, 'required': ['a{b}\\100%"'], 'additionalProperties': False},
        {'a{b}\\100%"': 'v{b}\\100%"'},
    ))
    cases.append(compare_case(
        'escaped pattern newline',
        {'type': 'string', 'pattern': r'^a\\b\{x\}%$'},
        'a\\b{x}%\n',
    ))

    rows = []
    for case in cases:
        flat = {'name': case['name'], 'all_same': case['all_same'], 'rows': case['rows']}
        rows.append(flat)
    out = Path(os.environ.get('FLEET_OUT', '/tmp')) / 'feature-results.json'
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding='utf-8')
    print('feature cases', len(rows), 'compile-code same', sum(r['all_same'] for r in rows), 'different', sum(not r['all_same'] for r in rows))
    for case in rows:
        print(case['name'], 'same' if case['all_same'] else 'DIFFERENT')
        for r in case['rows']:
            print(' ', r['detailed'], r['fast_fail'], r['compile'], r['code'], 'values', repr(r['compile_value'])[:100], repr(r['code_value'])[:100])
    bad = [r for r in rows if not r['all_same']]
    if bad:
        raise SystemExit(1)

main()
