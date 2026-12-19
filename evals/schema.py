"""Минимальный проверщик JSON Schema (draft 2020-12) на стандартной библиотеке.

Поддерживает подмножество ключей, используемое схемами набора: type, const, enum, required,
properties, additionalProperties, items, minItems, maxItems, uniqueItems, minLength,
maxLength, pattern, minimum, maximum, format=date-time, $ref внутри документа, allOf, anyOf, oneOf.
"""

import math
import re
from datetime import datetime

DIALECT = "https://json-schema.org/draft/2020-12/schema"


def _matches_type(value, type_name: str) -> bool:
    if type_name == "object":
        return isinstance(value, dict)
    if type_name == "array":
        return isinstance(value, list)
    if type_name == "string":
        return isinstance(value, str)
    if type_name == "boolean":
        return isinstance(value, bool)
    if type_name == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if type_name == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    if type_name == "null":
        return value is None
    return False


def _resolve_ref(root: dict, ref: str):
    if not ref.startswith("#/"):
        raise AssertionError(f"Неподдерживаемый $ref {ref}")
    target = root
    for part in ref[2:].split("/"):
        target = target[part.replace("~1", "/").replace("~0", "~")]
    return target


def validate_schema(instance, schema: dict, root: dict | None = None, path: str = "$") -> list[str]:
    root = root if root is not None else schema
    if "$ref" in schema:
        return validate_schema(instance, _resolve_ref(root, schema["$ref"]), root, path)

    errors: list[str] = []
    if "allOf" in schema:
        for branch in schema["allOf"]:
            errors.extend(validate_schema(instance, branch, root, path))
    for keyword in ("anyOf", "oneOf"):
        if keyword in schema:
            branches = [validate_schema(instance, branch, root, path) for branch in schema[keyword]]
            passed = sum(1 for branch in branches if not branch)
            if keyword == "anyOf" and not passed:
                first = branches[0][0] if branches and branches[0] else "-"
                errors.append(f"{path}: не соответствует ни одной схеме anyOf; первое расхождение: {first}")
            if keyword == "oneOf" and passed != 1:
                errors.append(f"{path}: соответствует {passed} схемам из oneOf, ожидалась одна")

    if "const" in schema and instance != schema["const"]:
        errors.append(f"{path}: ожидалось {schema['const']!r}, получено {instance!r}")
    if "enum" in schema and instance not in schema["enum"]:
        errors.append(f"{path}: значение {instance!r} вне {schema['enum']!r}")

    if "type" in schema:
        names = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_matches_type(instance, name) for name in names):
            errors.append(f"{path}: ожидался тип {names}, получено {type(instance).__name__}")
            return errors

    if isinstance(instance, dict):
        for req in schema.get("required", []):
            if req not in instance:
                errors.append(f"{path}: отсутствует обязательное поле {req!r}")
        props = schema.get("properties", {})
        extra = schema.get("additionalProperties", True)
        for key, value in instance.items():
            if key in props:
                errors.extend(validate_schema(value, props[key], root, f"{path}.{key}"))
            elif isinstance(extra, dict):
                errors.extend(validate_schema(value, extra, root, f"{path}.{key}"))
            elif extra is False:
                errors.append(f"{path}: запрещённое поле {key!r}")

    if isinstance(instance, list):
        if "minItems" in schema and len(instance) < schema["minItems"]:
            errors.append(f"{path}: элементов {len(instance)} < {schema['minItems']}")
        if "maxItems" in schema and len(instance) > schema["maxItems"]:
            errors.append(f"{path}: элементов {len(instance)} > {schema['maxItems']}")
        if schema.get("uniqueItems"):
            seen = [repr(item) for item in instance]
            if len(seen) != len(set(seen)):
                errors.append(f"{path}: элементы не уникальны")
        if "items" in schema:
            for idx, item in enumerate(instance):
                errors.extend(validate_schema(item, schema["items"], root, f"{path}[{idx}]"))

    if isinstance(instance, str):
        if "minLength" in schema and len(instance) < schema["minLength"]:
            errors.append(f"{path}: строка короче {schema['minLength']}")
        if "maxLength" in schema and len(instance) > schema["maxLength"]:
            errors.append(f"{path}: строка длиннее {schema['maxLength']}")
        if "pattern" in schema and not re.search(schema["pattern"], instance):
            errors.append(f"{path}: строка {instance!r} не соответствует {schema['pattern']}")
        if schema.get("format") == "date-time":
            try:
                parsed = datetime.fromisoformat(instance.replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    errors.append(f"{path}: date-time без часового пояса: {instance!r}")
            except ValueError:
                errors.append(f"{path}: некорректный date-time {instance!r}")

    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema and instance < schema["minimum"]:
            errors.append(f"{path}: {instance} < {schema['minimum']}")
        if "maximum" in schema and instance > schema["maximum"]:
            errors.append(f"{path}: {instance} > {schema['maximum']}")

    return errors
