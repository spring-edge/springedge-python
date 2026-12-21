import json
import math
import re

from .errors import ValidationError

_BLANK = re.compile(r"[ \t\n\r\f\v]*\Z")


def is_number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and not (isinstance(v, float) and not math.isfinite(v))


def is_blank(s):
    return _BLANK.match(s) is not None


def to_int(v):
    if is_number(v):
        return int(v)
    if isinstance(v, str) and re.fullmatch(r"-?[0-9]+", v.strip()):
        return int(v.strip())
    return None


def num_str(v):
    if isinstance(v, int):
        return str(v)
    return json.dumps(v)


def s(v):
    if isinstance(v, str):
        return v
    if is_number(v):
        return num_str(v)
    return None


def clean_param(v):
    """Template values: line breaks and tabs become spaces, repeated spaces collapse, ends trimmed."""
    if is_number(v):
        return num_str(v)
    if not isinstance(v, str):
        return None
    out = re.sub(r"[\r\n\t]+", " ", v)
    out = re.sub(r" {2,}", " ", out).strip(" ")
    return out or None


def require_text(value, field, maximum, allow_empty=False):
    if not isinstance(value, str):
        raise ValidationError("%s must be text" % field)
    if not allow_empty and is_blank(value):
        raise ValidationError("%s is empty" % field)
    if len(value) > maximum:
        raise ValidationError("%s is longer than %d characters" % (field, maximum))
    return value


def obj(v):
    return v if isinstance(v, dict) else {}


def lst(v):
    return v if isinstance(v, list) else []
