import re

from .errors import ValidationError
from .util import clean_param, is_blank, is_number, lst, obj, s

_VAR = re.compile(r"\{\{\s*([A-Za-z0-9_]+)\s*\}\}")
_DIGITS = re.compile(r"[0-9]+\Z")


def _variables_in(text):
    if not isinstance(text, str):
        return []
    seen = []
    for m in _VAR.finditer(text):
        if m.group(1) not in seen:
            seen.append(m.group(1))
    if seen and all(_DIGITS.match(v) for v in seen):
        seen.sort(key=int)
    return seen


def template_requirements(template):
    """What a template needs before it can be sent: header value, body variables, button values."""
    if not isinstance(template, dict) or not isinstance(template.get("name"), str) or is_blank(template["name"]):
        raise ValidationError("Template must have a name")
    req = {
        "name": template["name"],
        "language": s(template.get("language")) or "",
        "category": template["category"].upper() if isinstance(template.get("category"), str) else None,
        "header": None,
        "body": {"variables": [], "named": False},
        "buttons": [],
    }
    for c in lst(template.get("components")):
        if not isinstance(c, dict):
            continue
        ctype = str(c.get("type") or "").upper()
        if ctype == "HEADER":
            fmt = str(c.get("format") or "TEXT").upper()
            req["header"] = {"format": fmt, "variables": _variables_in(c.get("text")) if fmt == "TEXT" else []}
        elif ctype == "BODY":
            v = _variables_in(c.get("text"))
            req["body"] = {"variables": v, "named": bool(v) and not _DIGITS.match(v[0])}
        elif ctype == "BUTTONS" and isinstance(c.get("buttons"), list):
            for index, b in enumerate(c["buttons"]):
                bt = str(b.get("type") or "").upper() if isinstance(b, dict) else ""
                needs = False
                if bt == "URL":
                    needs = bool(_variables_in(b.get("url")))
                elif bt in ("COPY_CODE", "OTP"):
                    needs = True
                req["buttons"].append({"index": index, "type": bt, "needs_value": needs})
    return req


def build_template_components(template, values):
    """Builds the "components" list for a template from plain values and checks that every value the
    template needs is there (and nothing extra), so the send cannot fail with 131008, 132000 or 132012.

    values = {"body": [...] or {"name": value}, "header": {...}, "buttons": {"0": value}}
    """
    req = template_requirements(template)
    vals = values if isinstance(values, dict) else {}
    problems = []
    out = []

    # Header
    hv = vals.get("header")
    header = req["header"]
    if header is None:
        if hv is not None:
            problems.append("this template has no header")
    elif header["format"] == "TEXT":
        if not header["variables"]:
            if hv is not None:
                problems.append("this template's header has no variable")
        elif not isinstance(hv, dict) or "link" in hv or "id" in hv:
            problems.append("header needs {text}")
        else:
            t = clean_param(hv.get("text"))
            if t is None:
                problems.append("header text is missing")
            else:
                out.append({"type": "header", "parameters": [{"type": "text", "text": t}]})
    elif header["format"] in ("IMAGE", "VIDEO", "DOCUMENT"):
        kind = header["format"].lower()
        if not isinstance(hv, dict):
            problems.append("header needs a %s: {link} or {id}" % kind)
        else:
            has_link = hv.get("link") is not None
            has_id = hv.get("id") is not None
            media = {}
            if has_link == has_id:
                problems.append("header needs exactly one of link or id")
            elif has_link:
                if not isinstance(hv["link"], str) or not re.fullmatch(r"https://\S+", hv["link"], re.I):
                    problems.append("header link must be a public https:// address")
                else:
                    media["link"] = hv["link"]
            else:
                mid = s(hv["id"])
                if mid is None or is_blank(mid):
                    problems.append("header id is empty")
                else:
                    media["id"] = mid
            if "text" in hv:
                problems.append("header is a %s, not text" % kind)
            if hv.get("filename") is not None:
                if kind != "document":
                    problems.append("filename is only for a document header")
                elif not isinstance(hv["filename"], str) or is_blank(hv["filename"]):
                    problems.append("filename is empty")
                else:
                    media["filename"] = hv["filename"]
            out.append({"type": "header", "parameters": [{"type": kind, kind: media}]})
    elif header["format"] == "LOCATION":
        loc = obj(hv).get("location")
        if not isinstance(loc, dict) or not is_number(loc.get("latitude")) or not is_number(loc.get("longitude")):
            problems.append("header needs {location: {latitude, longitude}}")
        else:
            out.append({"type": "header", "parameters": [{"type": "location", "location": loc}]})
    else:
        problems.append("header format %s is not supported" % header["format"])

    # Body
    bv = vals.get("body")
    names = req["body"]["variables"]
    first_body_value = None
    if not names:
        if bv not in (None, [], {}, ()):
            problems.append("this template's body has no variables")
    else:
        ordered = None
        if req["body"]["named"]:
            if not isinstance(bv, dict):
                problems.append("body needs named values: " + ", ".join(names))
            else:
                for k in bv:
                    if str(k) not in names:
                        problems.append('body has no variable "%s"' % k)
                ordered = [bv.get(k) for k in names]
        elif isinstance(bv, (list, tuple)):
            if len(bv) != len(names):
                problems.append("body needs %d values, got %d" % (len(names), len(bv)))
            else:
                ordered = list(bv)
        elif isinstance(bv, dict):
            keyed = {str(k): v for k, v in bv.items()}
            if sorted(keyed) != sorted(names):
                problems.append("body needs values for " + ", ".join("{{%s}}" % n for n in names))
            else:
                ordered = [keyed[k] for k in names]
        else:
            problems.append("body needs %d values" % len(names))
        if ordered is not None:
            params = []
            for i, v in enumerate(ordered):
                t = clean_param(v)
                if t is None:
                    problems.append("body value {{%s}} is missing or empty" % names[i])
                    continue
                if i == 0:
                    first_body_value = t
                p = {"type": "text", "text": t}
                if req["body"]["named"]:
                    p["parameter_name"] = names[i]
                params.append(p)
            if len(params) == len(names):
                out.append({"type": "body", "parameters": params})

    # Buttons
    given = {}
    raw_buttons = vals.get("buttons")
    if isinstance(raw_buttons, (list, tuple)):
        given = {i: x for i, x in enumerate(raw_buttons) if x is not None}
    elif isinstance(raw_buttons, dict):
        for k, x in raw_buttons.items():
            if isinstance(k, int) and not isinstance(k, bool):
                given[k] = x
            elif isinstance(k, str) and _DIGITS.match(k):
                given[int(k)] = x
            else:
                problems.append('button key "%s" must be the button\'s place, from 0' % k)
    elif raw_buttons is not None:
        problems.append("buttons must be a list or a dict by place")
    by_index = {b["index"]: b for b in req["buttons"]}
    for idx in given:
        b = by_index.get(idx)
        if b is None or not b["needs_value"]:
            problems.append("button %d takes no value" % idx)
    for b in req["buttons"]:
        if not b["needs_value"]:
            continue
        raw = given.get(b["index"])
        if raw is None and req["category"] == "AUTHENTICATION" and len(names) == 1:
            raw = first_body_value
        t = clean_param(raw)
        if t is None:
            problems.append("button %d needs a value" % b["index"])
            continue
        if b["type"] == "COPY_CODE":
            out.append({"type": "button", "sub_type": "copy_code", "index": str(b["index"]),
                        "parameters": [{"type": "coupon_code", "coupon_code": t}]})
        else:
            out.append({"type": "button", "sub_type": "url", "index": str(b["index"]),
                        "parameters": [{"type": "text", "text": t}]})

    if problems:
        raise ValidationError('Template "%s": %s' % (req["name"], "; ".join(problems)))
    return out
