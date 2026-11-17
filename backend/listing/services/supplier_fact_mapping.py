"""Map proven product facts into the actual destination schema, never between scopes."""
from copy import deepcopy

PROVEN_FACT_ATTRS = frozenset({"material", "fabric_type", "fabric_weight", "capacity", "item_dimensions",
    "item_length_width", "item_length_width_height", "item_length_width_thickness", "item_length", "item_width", "item_height", "item_depth", "item_thickness",
    "item_depth_width_height", "item_width_height", "item_package_dimensions", "item_package_weight", "item_weight",
    "manufacturer_minimum_age", "manufacturer_maximum_age"})

UNITS = {"length": {"centimeters": 1, "millimeters": 10, "meters": 0.01, "inches": 1 / 2.54},
         "weight": {"grams": 1, "kilograms": 0.001, "ounces": 1 / 28.349523125, "pounds": 1 / 453.59237},
         "gsm": {"grams_per_square_meter": 1}}


def scalar(value, node):
    enums = node.get("enum")
    if enums:
        return next((e for e in enums if str(e).casefold() == str(value).casefold()), None)
    typ = node.get("type")
    if typ == "integer" and (not isinstance(value, (int, float)) or value != int(value)):
        return None
    if typ in ("integer", "number") and not isinstance(value, (int, float)):
        return None
    if typ == "string":
        value = str(value)
    if isinstance(value, (int, float)):
        if value < node.get("minimum", float("-inf")) or value > node.get("maximum", float("inf")):
            return None
    if isinstance(value, str) and len(value) > node.get("maxLength", 1000000):
        return None
    if typ == "integer":
        value = int(value)
    return value


def measure(value, node, kind):
    props = node.get("properties") or {}
    allowed = (props.get("unit") or {}).get("enum")
    unit = next((u for u in UNITS[kind] if not allowed or u in allowed), None)
    if not unit:
        return None
    value = scalar(round(float(value) * UNITS[kind][unit], 6), props.get("value") or {})
    return dict(value=value, unit=unit) if value is not None else None


def to_attributes(bundle, schema, marketplace_id, language_tag):
    props = schema.get("properties") or {}
    facts = bundle.get("facts") or {}
    result, sources = {}, {}

    def value(key):
        f = facts.get(key) or {}
        return f.get("value") if f.get("status") == "available" else None

    def put(attr, content, keys):
        node = (props.get(attr) or {}).get("items") or {}
        if not node or not isinstance(content, dict):
            return
        fields = node.get("properties") or {}
        if any(k not in fields for k in content):
            return
        if fields.get("marketplace_id") is not None:
            content["marketplace_id"] = marketplace_id
        if fields.get("language_tag") is not None:
            content["language_tag"] = language_tag
        if not all(k in content for k in node.get("required") or []):
            return
        result[attr] = [content]
        sources[attr] = [dict(field=k, **facts[k]) for k in keys]

    for attr, key in (("material", "material"), ("fabric_type", "fabric_type"),
                      ("color", "color"), ("size", "size"),
                      ("manufacturer_minimum_age", "manufacturer_minimum_age_months")):
        if attr not in props or value(key) is None:
            continue
        item = props[attr].get("items") or {}
        node = (item.get("properties") or {}).get("value") or {}
        v = scalar(value(key), node)
        if v is not None:
            put(attr, dict(value=v), [key])
    for attr, prefix, axes in (("item_dimensions", "item", ("length", "width", "height")),
                              ("item_length_width", "item", ("length", "width")),
                              ("item_width_height", "item", ("width", "height")),
                              ("item_length_width_height", "item", ("length", "width", "height")),
                              ("item_length_width_thickness", "item", ("length", "width", "thickness")),
                              ("item_depth_width_height", "item", ("depth", "width", "height")),
                              ("item_package_dimensions", "package", ("length", "width", "height"))):
        fields = ((props.get(attr) or {}).get("items") or {}).get("properties") or {}
        keys = [f"{prefix}_{axis}_cm" for axis in axes]
        if not fields or any(value(k) is None for k in keys):
            continue
        content = {axis: measure(value(key), fields.get(axis) or {}, "length") for axis, key in zip(axes, keys)}
        if all(content.values()):
            put(attr, content, keys)
    for axis in ("length", "width", "height", "depth", "thickness"):
        attr, key = "item_" + axis, f"item_{axis}_cm"
        if attr in props and value(key) is not None:
            put(attr, measure(value(key), props[attr].get("items") or {}, "length"), [key])
    for attr, key, kind in (("item_package_weight", "gross_weight_g", "weight"),
                            ("fabric_weight", "fabric_weight_gsm", "gsm")):
        if attr in props and value(key) is not None:
            put(attr, measure(value(key), props[attr].get("items") or {}, kind), [key])
    return result, sources


def fill_missing(attributes, suggestions):
    """Manual/current values are indivisible here; do not silently replace one axis."""
    for key, value in suggestions.items():
        if attributes.get(key) in (None, "", []):
            attributes[key] = deepcopy(value)
    return attributes
