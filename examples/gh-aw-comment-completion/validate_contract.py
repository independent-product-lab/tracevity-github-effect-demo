"""Validate the bundled, closed report/decision schemas using only Python's standard library."""

import json
import re
from datetime import datetime


class InvalidContract(ValueError):
    pass


def strict_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise InvalidContract("Duplicate JSON key.")
        value[key] = item
    return value


def decode(data):
    def invalid_constant(value):
        raise InvalidContract("Invalid JSON number.")

    return json.loads(
        data, object_pairs_hook=strict_object, parse_constant=invalid_constant
    )


def satisfies(value, schema):
    try:
        validate(value, schema)
        return True
    except InvalidContract:
        return False


def validate(value, schema):
    """Implement precisely the validation vocabulary in the bundled schemas."""
    if schema is True:
        return
    if schema is False:
        raise InvalidContract("Unexpected property.")
    types = {
        "object": dict,
        "array": list,
        "string": str,
        "integer": int,
        "null": type(None),
        "boolean": bool,
    }
    for key, rule in schema.items():
        valid = True
        if key in ("$schema", "$id", "title", "description", "then"):
            continue
        if key == "type":
            valid = type(value) is types[rule]
        elif key == "const":
            valid = type(value) is type(rule) and value == rule
        elif key == "enum":
            valid = any(type(value) is type(item) and value == item for item in rule)
        elif key == "allOf":
            for sub in rule:
                validate(value, sub)
        elif key == "anyOf":
            valid = any(satisfies(value, sub) for sub in rule)
        elif key == "if":
            if satisfies(value, rule):
                validate(value, schema["then"])
        elif key == "required":
            valid = isinstance(value, dict) and all(field in value for field in rule)
        elif key == "properties":
            for field, sub in rule.items():
                if field in value:
                    validate(value[field], sub)
        elif key == "additionalProperties":
            for field in set(value) - set(schema.get("properties", {})):
                validate(value[field], rule)
        elif key == "propertyNames":
            for field in value:
                validate(field, rule)
        elif key == "pattern":
            valid = re.search(rule, value) is not None
        elif key == "format":
            if rule != "date-time":
                raise InvalidContract("Unknown format.")
            try:
                valid = (
                    datetime.fromisoformat(value.replace("Z", "+00:00")).tzinfo
                    is not None
                )
            except ValueError:
                valid = False
        elif key == "items":
            for item in value:
                validate(item, rule)
        elif key == "contains":
            valid = any(satisfies(item, rule) for item in value)
        elif key == "uniqueItems":
            valid = not rule or len(
                {json.dumps(item, sort_keys=True) for item in value}
            ) == len(value)
        elif key in ("minLength", "minItems"):
            valid = len(value) >= rule
        elif key == "maxItems":
            valid = len(value) <= rule
        elif key == "minimum":
            valid = value >= rule
        elif key == "maximum":
            valid = value <= rule
        else:
            raise InvalidContract("Unknown schema keyword.")
        if not valid:
            raise InvalidContract(f"Contract constraint failed: {key}.")
