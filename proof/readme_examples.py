import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
import fastjsonschema

# README usage example.
point_schema = {
    'type': 'object',
    'properties': {
        'x': {'type': 'number'},
        'y': {'type': 'number'},
    },
    'required': ['x', 'y'],
    'additionalProperties': False,
}
point_validator = fastjsonschema.compile(point_schema)
assert point_validator({'x': 1.0, 'y': 2.0}) == {'x': 1.0, 'y': 2.0}
try:
    point_validator({'x': 1.0})
except fastjsonschema.JsonSchemaException:
    pass
else:
    raise AssertionError('invalid point accepted')

# API examples.
assert fastjsonschema.validate({'type': 'string'}, 'hello') == 'hello'
validate = fastjsonschema.compile({
    'type': 'object',
    'properties': {
        'a': {'type': 'number', 'default': 42},
    },
})
assert validate({}) == {'a': 42}
validate = fastjsonschema.compile({
    '$schema': 'http://json-schema.org/draft-04/schema',
    'type': 'number',
})
assert validate(1.5) == 1.5
validate = fastjsonschema.compile({'type': 'string'}, formats={
    'foo': r'foo|bar',
    'bar': lambda value: value in ('foo', 'bar'),
})
assert validate('hello') == 'hello'
validate = fastjsonschema.compile({'type': 'string', 'format': 'foo'}, formats={'foo': r'foo|bar'})
assert validate('foo') == 'foo'
try:
    validate('foobar')
except fastjsonschema.JsonSchemaException:
    pass
else:
    raise AssertionError('custom format prefix accepted')

code = fastjsonschema.compile_to_code({'type': 'string'})
namespace = {}
exec(code, namespace)
assert namespace['validate']('hello') == 'hello'
try:
    namespace['validate'](1)
except fastjsonschema.JsonSchemaException:
    pass
else:
    raise AssertionError('compile_to_code accepted a number')

print('README and API examples pass')
