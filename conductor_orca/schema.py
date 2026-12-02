"""Minimal JSON Schema (draft 2020-12 subset) validator, stdlib only, plus schema loading and stamping.

Supported: type (string or list), enum, const, required, properties, additionalProperties (bool or schema),
items, minItems, uniqueItems, minLength, pattern, minimum, minProperties, $ref (#/definitions/...), oneOf, anyOf.
Unknown keywords are ignored on purpose so schemas stay readable; the tests pin every keyword used by schemas/.
"""
import json
import os
import re

SCHEMA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "schemas")
SCHEMA_VERSION = 1

SCHEMAS = {
    "profile": "profile.schema.json",
    "providers": "providers.schema.json",
    "aliases": "aliases.schema.json",
    "task-spec": "task-spec.schema.json",
    "worker-report": "worker-report.schema.json",
    "ledger-line": "ledger-line.schema.json",
    "judge-log-line": "judge-log-line.schema.json",
    "install-manifest": "install-manifest.schema.json",
}


def load_schema(name):
    with open(os.path.join(SCHEMA_DIR, SCHEMAS[name])) as f:
        return json.load(f)


def _is(value, t):
    if t == "null":
        return value is None
    if t == "boolean":
        return isinstance(value, bool)
    if t == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if t == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if t == "string":
        return isinstance(value, str)
    if t == "array":
        return isinstance(value, list)
    if t == "object":
        return isinstance(value, dict)
    raise ValueError("unknown type %r" % t)


def _resolve(ref, root):
    if not ref.startswith("#/"):
        raise ValueError("only local $ref supported: %s" % ref)
    node = root
    for part in ref[2:].split("/"):
        node = node[part]
    return node


def _walk(value, schema, root, path, errors):
    if "$ref" in schema:
        schema = _resolve(schema["$ref"], root)
    t = schema.get("type")
    if t is not None:
        types = t if isinstance(t, list) else [t]
        if not any(_is(value, x) for x in types):
            errors.append("%s: expected %s, got %s" % (path, "|".join(types), type(value).__name__))
            return
    if "const" in schema and value != schema["const"]:
        errors.append("%s: must equal %r" % (path, schema["const"]))
    if "enum" in schema and value not in schema["enum"]:
        errors.append("%s: %r not in %s" % (path, value, schema["enum"]))
    for key, branch in (("oneOf", "exactly one"), ("anyOf", "at least one")):
        if key in schema:
            ok = sum(1 for s in schema[key] if not validate_node(value, s, root, path))
            if (key == "oneOf" and ok != 1) or (key == "anyOf" and ok < 1):
                errors.append("%s: must match %s of %s" % (path, branch, key))
    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            errors.append("%s: shorter than %d" % (path, schema["minLength"]))
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errors.append("%s: %r does not match %s" % (path, value, schema["pattern"]))
    if _is(value, "number") and "minimum" in schema and value < schema["minimum"]:
        errors.append("%s: %r below minimum %r" % (path, value, schema["minimum"]))
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            errors.append("%s: fewer than %d items" % (path, schema["minItems"]))
        if schema.get("uniqueItems") and len({json.dumps(x, sort_keys=True) for x in value}) != len(value):
            errors.append("%s: items are not unique" % path)
        if "items" in schema:
            for i, item in enumerate(value):
                _walk(item, schema["items"], root, "%s[%d]" % (path, i), errors)
    if isinstance(value, dict):
        if len(value) < schema.get("minProperties", 0):
            errors.append("%s: fewer than %d properties" % (path, schema["minProperties"]))
        for req in schema.get("required", []):
            if req not in value:
                errors.append("%s: missing required %r" % (path, req))
        props = schema.get("properties", {})
        extra = schema.get("additionalProperties", True)
        for k, v in value.items():
            p = "%s.%s" % (path, k)
            if k in props:
                _walk(v, props[k], root, p, errors)
            elif extra is False:
                errors.append("%s: unexpected property" % p)
            elif isinstance(extra, dict):
                _walk(v, extra, root, p, errors)


def validate_node(value, schema, root, path="$"):
    errors = []
    _walk(value, schema, root, path, errors)
    return errors


def validate(value, schema_name):
    """Return a list of error strings (empty = valid)."""
    schema = load_schema(schema_name)
    return validate_node(value, schema, schema)


def stamp(record):
    """Copy of `record` with the current schema_version (an existing different version is kept for validation to reject)."""
    out = dict(record)
    out.setdefault("schema_version", SCHEMA_VERSION)
    return out
