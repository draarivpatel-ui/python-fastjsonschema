import copy
import json
import os
import random
import subprocess
import sys
import traceback
from pathlib import Path

ROOT = Path.cwd()
sys.path.insert(0, str(ROOT))

import fastjsonschema
from fastjsonschema import compile as fjs_compile, compile_to_code
from fastjsonschema.exceptions import JsonSchemaValueException, JsonSchemaValuesException

print('fastjsonschema source', fastjsonschema.VERSION if hasattr(fastjsonschema, 'VERSION') else 'unknown')

# Independent validators.
import jsonschema
from jsonschema import validators as js_validators
try:
    import jsonschema_rs
except Exception as exc:
    jsonschema_rs = None
    print('jsonschema_rs import failed', repr(exc))
else:
    print('jsonschema_rs available', getattr(jsonschema_rs, '__version__', 'no-version'))

SCHEMA_URIS = {
    4: 'http://json-schema.org/draft-04/schema#',
    6: 'http://json-schema.org/draft-06/schema#',
    7: 'http://json-schema.org/draft-07/schema#',
}


def with_draft(schema, draft):
    schema = copy.deepcopy(schema)
    schema['$schema'] = SCHEMA_URIS[draft]
    return schema


def deepish_copy(x):
    return copy.deepcopy(x)


def scalar_wrong(value, rng):
    choices = [None, True, 0, 1, -1, 1.5, '', 'x', [], {}, [1], {'x': 1}]
    wrong = [x for x in choices if type(x) is not type(value) or x != value]
    return rng.choice(wrong)


def paths(value, base=(), depth=0):
    yield base, value
    if depth >= 4:
        return
    if isinstance(value, dict):
        for k, v in value.items():
            yield from paths(v, base + (k,), depth + 1)
    elif isinstance(value, list):
        for i, v in enumerate(value[:12]):
            yield from paths(v, base + (i,), depth + 1)


def get_path(value, path):
    for part in path:
        value = value[part]
    return value


def parent_path(value, path):
    if not path:
        return None, None
    parent = value
    for part in path[:-1]:
        parent = parent[part]
    return parent, path[-1]


def mutate_instance(data, rng, iteration):
    value = copy.deepcopy(data)
    ps = list(paths(value))
    ps = [p for p in ps if p[0]] or [((), value)]
    path, old = rng.choice(ps)
    action = rng.choice([
        'wrong_type', 'null', 'number_up', 'number_down', 'long_string', 'empty_string',
        'drop_key', 'add_key', 'duplicate_item', 'append_wrong', 'bool_not', 'unicode',
    ])
    parent, last = parent_path(value, path)
    def replace(new):
        nonlocal value
        if not path:
            value = new
        elif isinstance(parent, list) and isinstance(last, int):
            parent[last] = new
        elif isinstance(parent, dict):
            parent[last] = new
    if action == 'wrong_type':
        replace(scalar_wrong(old, rng))
    elif action == 'null':
        replace(None)
    elif action == 'number_up':
        replace((old + 97) if isinstance(old, (int, float)) and not isinstance(old, bool) else 999999)
    elif action == 'number_down':
        replace((old - 97) if isinstance(old, (int, float)) and not isinstance(old, bool) else -999999)
    elif action == 'long_string':
        replace((str(old) + 'x' * rng.choice([8, 80, 500])) if isinstance(old, str) else 'x' * 500)
    elif action == 'empty_string':
        replace('')
    elif action == 'drop_key':
        if isinstance(old, dict) and old:
            old.pop(rng.choice(list(old)), None)
        elif isinstance(parent, dict):
            parent.pop(last, None)
        elif isinstance(parent, list) and isinstance(last, int) and parent:
            parent.pop(last)
        else:
            replace(scalar_wrong(old, rng))
    elif action == 'add_key':
        key = rng.choice(['extra', 'unexpected', 'z extra', 'x{y}', '100%'])
        if isinstance(old, dict):
            old[key] = rng.choice([None, True, 3, 'extra'])
        elif isinstance(value, dict):
            value[key] = rng.choice([None, True, 3, 'extra'])
        else:
            replace(scalar_wrong(old, rng))
    elif action == 'duplicate_item':
        if isinstance(old, list) and old:
            old.append(copy.deepcopy(old[0]))
        elif isinstance(parent, list) and isinstance(last, int):
            parent.append(copy.deepcopy(old))
        else:
            replace(scalar_wrong(old, rng))
    elif action == 'append_wrong':
        if isinstance(old, list):
            old.append({'wrong': ['type']})
        elif isinstance(parent, list) and isinstance(last, int):
            parent.append({'wrong': ['type']})
        else:
            replace(scalar_wrong(old, rng))
    elif action == 'bool_not':
        replace((not old) if isinstance(old, bool) else True)
    elif action == 'unicode':
        replace(rng.choice(['é', 'e\u0301', '字', 'a\nb', '{x}', '100%', 'a\\b', 'a"b']))
    return value


def package_schema(draft, rng):
    ver = rng.randint(0, 9)
    schema = {
        'type': 'object',
        'required': ['name', 'version'],
        'properties': {
            'name': {'type': 'string', 'pattern': r'^[a-z0-9][a-z0-9._-]{0,99}$', 'minLength': 1, 'maxLength': 100},
            'version': {'type': 'string', 'pattern': r'^[0-9]+\.[0-9]+\.[0-9]+$'},
            'private': {'type': 'boolean'},
            'description': {'type': 'string', 'maxLength': 200},
            'scripts': {'type': 'object', 'additionalProperties': {'type': 'string'}},
            'dependencies': {'type': 'object', 'additionalProperties': {'type': 'string', 'minLength': 1}},
            'engines': {'type': 'object', 'properties': {'node': {'type': 'string'}}},
        },
        'additionalProperties': rng.choice([True, False]),
    }
    data = {
        'name': 'ordinary-package-' + str(rng.randint(1, 99)),
        'version': f'{ver}.{rng.randint(0, 20)}.{rng.randint(0, 20)}',
        'private': rng.choice([True, False]),
        'scripts': {'test': 'node test.js', 'build': 'make build'},
        'dependencies': {'left-pad': '^1.0.0'},
    }
    return schema, data


def pyproject_schema(draft, rng):
    schema = {
        'type': 'object',
        'required': ['project'],
        'properties': {
            'build-system': {
                'type': 'object',
                'required': ['requires', 'build-backend'],
                'properties': {
                    'requires': {'type': 'array', 'items': {'type': 'string', 'minLength': 1}, 'minItems': 1, 'uniqueItems': True},
                    'build-backend': {'type': 'string'},
                },
                'additionalProperties': False,
            },
            'project': {
                'type': 'object',
                'required': ['name', 'version'],
                'properties': {
                    'name': {'type': 'string', 'pattern': r'^[A-Za-z0-9][A-Za-z0-9._-]*$'},
                    'version': {'type': 'string'},
                    'description': {'type': 'string'},
                    'requires-python': {'type': 'string', 'pattern': r'^>=[0-9]+\.[0-9]+$'},
                    'dependencies': {'type': 'array', 'items': {'type': 'string'}, 'uniqueItems': True},
                    'optional-dependencies': {'type': 'object', 'additionalProperties': {'type': 'array', 'items': {'type': 'string'}}},
                },
                'additionalProperties': True,
            },
        },
        'additionalProperties': False,
    }
    data = {
        'build-system': {'requires': ['setuptools>=68'], 'build-backend': 'setuptools.build_meta'},
        'project': {
            'name': 'ordinary-tool', 'version': '1.2.3', 'requires-python': '>=3.10',
            'dependencies': ['requests>=2', 'click'],
            'optional-dependencies': {'dev': ['pytest']},
        },
    }
    return schema, data


def workflow_schema(draft, rng):
    step_common = {'type': 'object', 'properties': {'name': {'type': 'string'}, 'run': {'type': 'string'}, 'uses': {'type': 'string'}}, 'additionalProperties': True}
    schema = {
        'type': 'object',
        'required': ['on', 'jobs'],
        'properties': {
            'name': {'type': 'string'},
            'on': {'type': ['object', 'string', 'array']},
            'permissions': {'type': 'object', 'additionalProperties': {'enum': ['none', 'read', 'write']}},
            'jobs': {
                'type': 'object', 'minProperties': 1,
                'patternProperties': {
                    r'^[A-Za-z_][A-Za-z0-9_-]*$': {
                        'type': 'object', 'required': ['runs-on', 'steps'],
                        'properties': {
                            'runs-on': {'type': ['string', 'array']},
                            'strategy': {'type': 'object'},
                            'steps': {'type': 'array', 'items': step_common, 'minItems': 1},
                        },
                        'additionalProperties': True,
                    }
                },
                'additionalProperties': False,
            },
        },
        'additionalProperties': False,
    }
    data = {'name': 'CI', 'on': {'push': {'branches': ['main']}, 'pull_request': {}},
            'jobs': {'test': {'runs-on': 'ubuntu-latest', 'steps': [{'uses': 'actions/checkout@v4'}, {'run': 'make test'}]}}}
    return schema, data


def openapi_schema(draft, rng):
    schema = {
        'type': 'object', 'required': ['openapi', 'info', 'paths'],
        'properties': {
            'openapi': {'type': 'string', 'pattern': r'^3\.[01]\.[0-9]+$'},
            'info': {'type': 'object', 'required': ['title', 'version'], 'properties': {'title': {'type': 'string', 'minLength': 1}, 'version': {'type': 'string'}}, 'additionalProperties': True},
            'paths': {'type': 'object', 'additionalProperties': {'type': 'object'}},
            'servers': {'type': 'array', 'items': {'type': 'object', 'required': ['url'], 'properties': {'url': {'type': 'string', 'minLength': 1}}}},
        },
        'additionalProperties': True,
    }
    data = {'openapi': '3.0.3', 'info': {'title': 'Small service', 'version': '1.0.0'}, 'paths': {'/health': {'get': {'responses': {'200': {'description': 'ok'}}}}}, 'servers': [{'url': 'https://api.example.test'}]}
    return schema, data


def config_schema(draft, rng):
    schema = {
        'type': 'object', 'required': ['host', 'port'],
        'properties': {
            'host': {'type': 'string', 'pattern': r'^[a-z0-9.-]+$', 'minLength': 1},
            'port': {'type': 'integer', 'minimum': 1, 'maximum': 65535},
            'tls': {'type': 'boolean'},
            'workers': {'type': 'integer', 'minimum': 1, 'multipleOf': 1},
            'endpoints': {'type': 'array', 'uniqueItems': True, 'items': {'type': 'object', 'required': ['path', 'method'], 'properties': {'path': {'type': 'string', 'pattern': r'^/[-a-zA-Z0-9_/]*$'}, 'method': {'enum': ['GET', 'POST', 'PUT', 'DELETE']}, 'timeout_ms': {'type': 'number', 'minimum': 0}}, 'additionalProperties': False}},
        },
        'additionalProperties': False,
    }
    data = {'host': 'service.local', 'port': rng.randint(1, 65535), 'tls': True, 'workers': 4,
            'endpoints': [{'path': '/health', 'method': 'GET', 'timeout_ms': 100}, {'path': '/submit', 'method': 'POST'}]}
    return schema, data


def user_schema(draft, rng):
    schema = {
        'type': 'object', 'required': ['id', 'name'],
        'properties': {
            'id': {'type': 'integer', 'minimum': 1},
            'name': {'type': 'string', 'minLength': 2, 'maxLength': 80},
            'email': {'type': 'string', 'pattern': r'^[^@\s]+@[^@\s]+\.[^@\s]+$'},
            'tags': {'type': 'array', 'items': {'type': 'string', 'minLength': 1}, 'uniqueItems': True, 'maxItems': 8},
            'address': {'type': 'object', 'properties': {'city': {'type': 'string'}, 'zip': {'type': 'string', 'pattern': r'^[0-9]{5}$'}}},
        },
        'dependencies': {'address': ['email']},
        'additionalProperties': False,
    }
    data = {'id': rng.randint(1, 9999), 'name': 'Aariv Example', 'email': 'user@example.test', 'tags': ['admin', 'owner'], 'address': {'city': 'Town', 'zip': '12345'}}
    return schema, data


def composed_schema(draft, rng):
    if draft == 4:
        schema = {
            'type': 'object',
            'properties': {'value': {'anyOf': [{'type': 'integer', 'minimum': 1}, {'type': 'string', 'minLength': 2}]}, 'mode': {'enum': ['a', 'b']}},
            'additionalProperties': False,
        }
    else:
        schema = {
            'type': 'object',
            'properties': {
                'value': {'oneOf': [{'type': 'integer', 'minimum': 1, 'maximum': 100}, {'type': 'string', 'minLength': 2, 'maxLength': 20}]},
                'mode': {'enum': ['a', 'b']},
                'kind': {'const': 'ordinary'},
            },
            'required': ['value'],
            'additionalProperties': False,
        }
    data = {'value': rng.choice([5, 'good']), 'mode': 'a'}
    if draft != 4:
        data['kind'] = 'ordinary'
    return schema, data


def refs_schema(draft, rng):
    schema = {
        'type': 'object',
        'definitions': {
            'positive-int': {'type': 'integer', 'minimum': 1},
            'label': {'type': 'string', 'minLength': 1, 'maxLength': 40},
        },
        'properties': {
            'id': {'$ref': '#/definitions/positive-int'},
            'label': {'$ref': '#/definitions/label'},
            'child': {'type': 'object', 'properties': {'id': {'$ref': '#/definitions/positive-int'}}},
        },
        'required': ['id'],
        'additionalProperties': False,
    }
    data = {'id': rng.randint(1, 999), 'label': 'release', 'child': {'id': 4}}
    return schema, data


def property_names_schema(draft, rng):
    if draft == 4:
        schema = {'type': 'object', 'patternProperties': {r'^[a-z][a-z0-9_]{0,9}$': {'type': 'integer'}}, 'additionalProperties': False}
    else:
        schema = {'type': 'object', 'propertyNames': {'type': 'string', 'pattern': r'^[a-z][a-z0-9_]{0,9}$'}, 'additionalProperties': {'type': 'integer'}}
    data = {'alpha': 1, 'beta2': 2}
    return schema, data


def array_schema(draft, rng):
    if draft == 4:
        schema = {'type': 'array', 'items': [{'type': 'string'}, {'type': 'integer'}], 'additionalItems': False, 'minItems': 2, 'maxItems': 2}
        data = ['tag', rng.randint(0, 100)]
    else:
        schema = {'type': 'array', 'items': {'type': ['string', 'integer']}, 'contains': {'type': 'integer', 'minimum': 1}, 'minItems': 1, 'uniqueItems': True}
        data = ['tag', rng.randint(1, 100)]
    return schema, data


def conditional_schema(draft, rng):
    if draft < 7:
        schema = {'type': 'object', 'properties': {'country': {'type': 'string'}, 'postal_code': {'type': 'string'}}, 'dependencies': {'country': ['postal_code']}}
    else:
        schema = {'type': 'object', 'properties': {'country': {'const': 'US'}, 'postal_code': {'type': 'string'}}, 'if': {'properties': {'country': {'const': 'US'}}}, 'then': {'required': ['postal_code']}, 'else': {'required': ['country']}}
    data = {'country': 'US', 'postal_code': '12345'}
    return schema, data


def unicode_keys_schema(draft, rng):
    schema = {
        'type': 'object',
        'properties': {
            'café': {'type': 'string'},
            '100%': {'type': 'integer'},
            'a{b}': {'type': 'boolean'},
            'line\nend': {'type': 'string'},
            'quote"x': {'type': 'string'},
            'back\\slash': {'type': 'string'},
        },
        'required': ['café', '100%'],
        'additionalProperties': False,
    }
    data = {'café': 'éclair', '100%': rng.randint(1, 99), 'a{b}': True, 'line\nend': 'x', 'quote"x': 'y', 'back\\slash': 'z'}
    return schema, data


FAMILIES = [
    ('package-json', package_schema), ('pyproject', pyproject_schema), ('github-workflow', workflow_schema),
    ('openapi', openapi_schema), ('service-config', config_schema), ('user-record', user_schema),
    ('composed', composed_schema), ('local-refs', refs_schema), ('property-names', property_names_schema),
    ('arrays', array_schema), ('conditional', conditional_schema), ('unicode-keys', unicode_keys_schema),
]


def ordinary_cases(seed=20261231):
    rng = random.Random(seed)
    cases = []
    for family, maker in FAMILIES:
        reps = 16 if family not in ('unicode-keys', 'local-refs') else 24
        for rep in range(reps):
            draft = [4, 6, 7][rep % 3]
            schema, valid = maker(draft, rng)
            schema = with_draft(schema, draft)
            cases.append({'family': family, 'draft': draft, 'schema': schema, 'data': valid, 'origin': 'validish'})
            for mi in range(3):
                cases.append({'family': family, 'draft': draft, 'schema': schema, 'data': mutate_instance(valid, rng, mi), 'origin': 'mutated'})
    return cases


def simple_random_cases(seed=991, count=4200):
    rng = random.Random(seed)
    cases = []
    atoms = [None, True, False, 0, 1, -1, 2.5, '', 'x', 'abc', 'é', 'a\nb', [], [1], [1, 2], {}, {'a': 1}, {'a': [1, {'b': 'x'}]}]
    schema_pool = [
        {'type': 'object', 'properties': {'a': {'type': 'integer'}, 'b': {'type': 'string'}}, 'required': ['a'], 'additionalProperties': False},
        {'type': 'array', 'items': {'type': 'number'}, 'minItems': 1, 'maxItems': 4},
        {'anyOf': [{'type': 'string', 'minLength': 2}, {'type': 'integer', 'minimum': 0}]},
        {'oneOf': [{'type': 'boolean'}, {'type': 'null'}]},
        {'type': 'object', 'additionalProperties': {'type': ['string', 'number']}},
        {'type': 'string', 'pattern': r'^[a-z0-9_-]{1,12}$'},
        {'type': 'number', 'minimum': -10, 'maximum': 10},
        {'type': 'integer', 'multipleOf': 3},
        {'type': 'array', 'uniqueItems': True},
        {'enum': [None, True, 1, 'x', [1, 2], {'a': 1}]},
    ]
    for i in range(count):
        draft = [4, 6, 7][i % 3]
        base = copy.deepcopy(schema_pool[rng.randrange(len(schema_pool))])
        if draft == 4 and 'oneOf' in base and any(x is None for x in [True]):
            pass
        schema = with_draft(base, draft)
        data = copy.deepcopy(rng.choice(atoms))
        if rng.random() < 0.5:
            data = mutate_instance(data if isinstance(data, (dict, list)) else {'v': data}, rng, i)
            if rng.random() < 0.4 and isinstance(data, dict) and 'v' in data and len(data) == 1:
                data = data['v']
        cases.append({'family': 'random-simple', 'draft': draft, 'schema': schema, 'data': data, 'origin': 'random'})
    return cases


def target_cases():
    chars = ['quote"x', 'back\\slash', 'line\nend', 'a{b}', '100%', 'é', 'e\u0301']
    out = []
    for i, key in enumerate(chars):
        for draft in (4, 6, 7):
            schema = {'type': 'object', 'properties': {key: {'type': 'string', 'enum': ['ok"', 'a\\b', 'line\nend', '{v}', '100%']}}, 'required': [key], 'additionalProperties': False}
            schema = with_draft(schema, draft)
            out.append({'family': 'escaping', 'draft': draft, 'schema': schema, 'data': {key: 'ok"'}, 'origin': 'escape-valid'})
            out.append({'family': 'escaping', 'draft': draft, 'schema': schema, 'data': {key: 'wrong'}, 'origin': 'escape-invalid'})
            pat_schema = {'type': 'string', 'pattern': r'^a\\b\{x\}%$'}
            pat_schema = with_draft(pat_schema, draft)
            out.append({'family': 'escaping', 'draft': draft, 'schema': pat_schema, 'data': 'a\\b{x}%', 'origin': 'pattern-valid'})
            out.append({'family': 'escaping', 'draft': draft, 'schema': pat_schema, 'data': 'a\\b{x}%\n', 'origin': 'pattern-newline'})
    # Defaults and option consistency.
    default_schema = {'type': 'object', 'properties': {'a': {'type': 'integer', 'default': 3}, 'b': {'type': 'string'}}, 'additionalProperties': False}
    for draft in (4, 6, 7):
        out.append({'family': 'defaults', 'draft': draft, 'schema': with_draft(default_schema, draft), 'data': {}, 'origin': 'default-missing'})
    return out


def outcome_fjs(schema, data, use_code=False, **kw):
    try:
        if use_code:
            code = compile_to_code(copy.deepcopy(schema), **kw)
            ns = {}
            exec(code, ns)
            func = ns.get('validate')
            if func is None:
                funcs = [v for k, v in ns.items() if k.startswith('validate') and callable(v)]
                func = funcs[0] if funcs else None
            if func is None:
                return {'result': 'compile_error', 'error': 'NoValidateFunction'}
            validator = func
        else:
            validator = fjs_compile(copy.deepcopy(schema), **kw)
    except Exception as exc:
        return {'result': 'compile_error', 'error': type(exc).__name__, 'message': str(exc)[:180]}
    try:
        validator(copy.deepcopy(data))
        return {'result': 'valid'}
    except (JsonSchemaValueException, JsonSchemaValuesException) as exc:
        return {'result': 'invalid', 'error': type(exc).__name__, 'message': str(exc)[:180]}
    except Exception as exc:
        return {'result': 'validation_error', 'error': type(exc).__name__, 'message': str(exc)[:180]}


def outcome_jsonschema(schema, data):
    try:
        schema = copy.deepcopy(schema)
        cls = js_validators.validator_for(schema)
        checker = jsonschema.FormatChecker()
        validator = cls(schema, format_checker=checker)
    except Exception as exc:
        return {'result': 'compile_error', 'error': type(exc).__name__, 'message': str(exc)[:180]}
    try:
        validator.validate(copy.deepcopy(data))
        return {'result': 'valid'}
    except jsonschema.ValidationError as exc:
        return {'result': 'invalid', 'error': 'ValidationError', 'message': str(exc)[:180]}
    except Exception as exc:
        return {'result': 'validation_error', 'error': type(exc).__name__, 'message': str(exc)[:180]}


def outcome_rs(schema, data):
    if jsonschema_rs is None:
        return {'result': 'unavailable'}
    try:
        validator = jsonschema_rs.validator_for(copy.deepcopy(schema))
    except Exception as exc:
        return {'result': 'compile_error', 'error': type(exc).__name__, 'message': str(exc)[:180]}
    try:
        if validator.is_valid(copy.deepcopy(data)):
            return {'result': 'valid'}
        return {'result': 'invalid'}
    except Exception as exc:
        return {'result': 'validation_error', 'error': type(exc).__name__, 'message': str(exc)[:180]}


def vi(out):
    if out['result'] == 'valid':
        return True
    if out['result'] == 'invalid':
        return False
    return None


def main():
    cases = ordinary_cases() + simple_random_cases() + target_cases()
    rng = random.Random(4)
    rows = []
    schema_cache = {}
    for idx, case in enumerate(cases):
        schema_key = json.dumps(case['schema'], sort_keys=True, separators=(',', ':'), ensure_ascii=False)
        if schema_key not in schema_cache:
            schema_cache[schema_key] = {
                'fjs': outcome_fjs(case['schema'], None, use_code=False),
                'code_compile': None,
            }
        # Compilation is per validator. Compile once here by testing a dummy only when needed is not possible,
        # so outcome functions compile for each pair; keep them small.
        fjs = outcome_fjs(case['schema'], case['data'])
        code = outcome_fjs(case['schema'], case['data'], use_code=True)
        js = outcome_jsonschema(case['schema'], case['data'])
        rs = outcome_rs(case['schema'], case['data'])
        row = {'idx': idx, 'family': case['family'], 'draft': case['draft'], 'origin': case['origin'], 'schema': case['schema'], 'data': case['data'], 'fjs': fjs, 'code': code, 'jsonschema': js, 'jsonschema_rs': rs}
        fv, cv, jv, rv = vi(fjs), vi(code), vi(js), vi(rs)
        row['fast_vs_code_mismatch'] = fv is not None and cv is not None and fv != cv
        row['independent_agree'] = jv is not None and rv is not None and jv == rv
        row['fast_differs_consensus'] = jv is not None and rv is not None and jv == rv and fv is not None and fv != jv
        row['fast_differs_jsonschema'] = jv is not None and fv is not None and fv != jv
        row['fast_differs_rs'] = rv is not None and fv is not None and fv != rv
        rows.append(row)

    out_path = Path(os.environ.get('FLEET_OUT', '/tmp')) / 'diff-results.json'
    out_path.write_text(json.dumps(rows, ensure_ascii=False, indent=2, sort_keys=True), encoding='utf-8')

    print('cases', len(rows))
    print('fast valid', sum(r['fjs']['result'] == 'valid' for r in rows), 'invalid', sum(r['fjs']['result'] == 'invalid' for r in rows), 'compile_error', sum(r['fjs']['result'] == 'compile_error' for r in rows), 'validation_error', sum(r['fjs']['result'] == 'validation_error' for r in rows))
    print('jsonschema compile_error', sum(r['jsonschema']['result'] == 'compile_error' for r in rows), 'rs compile_error', sum(r['jsonschema_rs']['result'] == 'compile_error' for r in rows))
    print('independent agreements', sum(r['independent_agree'] for r in rows), 'fast differs consensus', sum(r['fast_differs_consensus'] for r in rows), 'fast vs code mismatch', sum(r['fast_vs_code_mismatch'] for r in rows))
    import collections
    for name, pred in [
        ('fast_differs_consensus', lambda r: r['fast_differs_consensus']),
        ('fast_vs_code_mismatch', lambda r: r['fast_vs_code_mismatch']),
        ('fast_compile_error', lambda r: r['fjs']['result'] == 'compile_error'),
        ('fast_validation_error', lambda r: r['fjs']['result'] == 'validation_error'),
        ('independent_disagree', lambda r: vi(r['jsonschema']) is not None and vi(r['jsonschema_rs']) is not None and vi(r['jsonschema']) != vi(r['jsonschema_rs'])),
    ]:
        subset = [r for r in rows if pred(r)]
        print('\n##', name, len(subset))
        print('by family', collections.Counter((r['family'], r['draft']) for r in subset).most_common(15))
        for r in subset[:40]:
            print(json.dumps({
                'idx': r['idx'], 'family': r['family'], 'draft': r['draft'], 'origin': r['origin'],
                'schema': r['schema'], 'data': r['data'], 'fjs': r['fjs'], 'code': r['code'], 'jsonschema': r['jsonschema'], 'rs': r['jsonschema_rs'],
            }, ensure_ascii=False)[:1600])

main()
