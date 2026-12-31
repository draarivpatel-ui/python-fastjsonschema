import copy
import json
import sys
from pathlib import Path

ROOT = Path.cwd()

def load_fastjsonschema(mode):
    for key in list(sys.modules):
        if key == 'fastjsonschema' or key.startswith('fastjsonschema.'):
            del sys.modules[key]
    sys.path = [p for p in sys.path if p not in (str(ROOT), '')]
    if mode == 'master':
        sys.path.insert(0, str(ROOT))
    else:
        sys.path.insert(0, '/tmp/fjs-release')
    import fastjsonschema
    return fastjsonschema

def outcome(fjs, schema, value, use_code=False):
    try:
        if use_code:
            ns = {}
            exec(fjs.compile_to_code(copy.deepcopy(schema)), ns)
            validator = ns['validate']
        else:
            validator = fjs.compile(copy.deepcopy(schema))
    except Exception as exc:
        return 'compile_error:' + type(exc).__name__
    try:
        validator(copy.deepcopy(value))
        return 'valid'
    except Exception as exc:
        return 'invalid:' + type(exc).__name__

def host(length):
    # Four labels with the maximum length of 63 except the last one, no trailing dot.
    if length < 4:
        return 'a' * length
    labels = ['a' * 63, 'b' * 63, 'c' * 63]
    last_len = length - (63 + 1) * 3
    if last_len <= 0:
        return ('a' * 63 + '.') * 3 + 'd' * max(1, length - 192)
    return '.'.join(labels + ['d' * last_len])

official = 'abcdefghijklmnopqrstuvwxyzabcdefghijklmnopqrstuvwxyzabcdefghijk.abcdefghijklmnopqrstuvwxyzabcdefghijklmnopqrstuvwxyzabcdefghijk.abcdefghijklmnopqrstuvwxyzabcdefghijklmnopqrstuvwxyzabcdefghijk.abcdefghijklmnopqrstuvwxyzabcdefghijklmnopqrstuvwxyzabcdefghijk.com'
values = [('len252', host(252)), ('len253', host(253)), ('len254', host(254)), ('official-long', official)]
print('lengths', [(k, len(v)) for k, v in values])

import jsonschema_rs
print('jsonschema-rs results')
for draft, uri in [(4, 'http://json-schema.org/draft-04/schema#'), (6, 'http://json-schema.org/draft-06/schema#'), (7, 'http://json-schema.org/draft-07/schema#')]:
    schema = {'$schema': uri, 'format': 'hostname'}
    try:
        validator = jsonschema_rs.validator_for(schema, validate_formats=True)
        print('draft', draft, [(k, validator.is_valid(v)) for k, v in values])
    except Exception as exc:
        print('draft', draft, 'compile-error', type(exc).__name__, str(exc))

for mode in ('release', 'master'):
    fjs = load_fastjsonschema(mode)
    print(mode, 'version', fjs.VERSION, 'module', fjs.__file__)
    for draft, uri in [(4, 'http://json-schema.org/draft-04/schema#'), (6, 'http://json-schema.org/draft-06/schema#'), (7, 'http://json-schema.org/draft-07/schema#')]:
        schema = {'$schema': uri, 'format': 'hostname'}
        print(mode, 'draft', draft, 'compile', [(k, outcome(fjs, schema, v)) for k, v in values])
        print(mode, 'draft', draft, 'code', [(k, outcome(fjs, schema, v, True)) for k, v in values])
