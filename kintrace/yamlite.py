"""A tiny YAML subset reader/writer, so kintrace has zero dependencies.

Supported (and that is all kintrace files use):
  key: scalar                 # str, int, float, true/false, null, "quoted"
  key: [a, b, "c d"]          # inline list of scalars
  key:                        # block list of scalars
    - a
    - b
  - key: v                    # top-level list of flat maps (leads.yaml)
    other: [x, y]

If PyYAML is installed it is tried first, so richer YAML still works; text it
rejects falls back to this lenient reader.
"""
from __future__ import annotations

import json
import re

try:  # pragma: no cover - optional
    import yaml as _pyyaml  # type: ignore
except Exception:  # noqa: BLE001
    _pyyaml = None

if _pyyaml is not None:

    class _StrDateLoader(_pyyaml.SafeLoader):
        """SafeLoader that keeps bare dates (2026-11-30) as strings, like the built-in reader."""

    _StrDateLoader.yaml_implicit_resolvers = {
        k: [(tag, rx) for tag, rx in v if tag != "tag:yaml.org,2002:timestamp"]
        for k, v in _pyyaml.SafeLoader.yaml_implicit_resolvers.items()
    }


def _scalar(s: str):
    s = s.strip()
    if s == "" or s in ("~", "null", "None"):
        return None
    if (s[0] == s[-1]) and s[0] in "\"'" and len(s) >= 2:
        inner = s[1:-1]
        return inner.replace('\\"', '"') if s[0] == '"' else inner.replace("''", "'")
    low = s.lower()
    if low in ("true", "yes"):
        return True
    if low in ("false", "no"):
        return False
    if re.fullmatch(r"-?\d+", s):
        return int(s)
    if re.fullmatch(r"-?\d+\.\d+", s):
        return float(s)
    return s


def _split_inline(s: str) -> list[str]:
    out, buf, quote = [], "", None
    for ch in s:
        if quote:
            buf += ch
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
            buf += ch
        elif ch == ",":
            out.append(buf)
            buf = ""
        else:
            buf += ch
    if buf.strip():
        out.append(buf)
    return out


def _value(s: str):
    s = s.strip()
    # strip trailing comment (only when preceded by space and not inside quotes)
    if " #" in s and not (s.startswith('"') or s.startswith("'")):
        s = s.split(" #", 1)[0].rstrip()
    if s.startswith("[") and s.endswith("]"):
        return [_scalar(x) for x in _split_inline(s[1:-1])]
    return _scalar(s)


def loads(text: str):
    if _pyyaml is not None:
        try:
            return _pyyaml.load(text, Loader=_StrDateLoader)
        except _pyyaml.YAMLError:
            # PyYAML is strict (e.g. rejects `title: A: b`); the lenient built-in
            # reader accepts the plain-text values agents routinely write.
            pass
    lines = [ln.rstrip("\n") for ln in text.splitlines()]
    lines = [ln for ln in lines if ln.strip() and not ln.lstrip().startswith("#")]
    if not lines:
        return None
    if lines[0].startswith("- ") or lines[0] == "-":
        return _parse_list_of_maps(lines)
    return _parse_map(lines, 0)[0]


def _indent(ln: str) -> int:
    return len(ln) - len(ln.lstrip(" "))


def _parse_map(lines, i, base_indent=0):
    out: dict = {}
    while i < len(lines):
        ln = lines[i]
        ind = _indent(ln)
        if ind < base_indent:
            break
        body = ln.strip()
        if body.startswith("- "):
            break
        if ":" not in body:
            i += 1
            continue
        key, rest = body.split(":", 1)
        key = key.strip().strip("\"'")
        rest = rest.strip()
        i += 1
        if rest == "":
            items = []
            while i < len(lines) and _indent(lines[i]) > ind and lines[i].strip().startswith("-"):
                items.append(_value(lines[i].strip()[1:]))
                i += 1
            out[key] = items if items else None
        elif rest in ("|", ">"):
            buf = []
            while i < len(lines) and _indent(lines[i]) > ind:
                buf.append(lines[i].strip())
                i += 1
            out[key] = ("\n" if rest == "|" else " ").join(buf)
        else:
            out[key] = _value(rest)
    return out, i


def _parse_list_of_maps(lines):
    items, i = [], 0
    while i < len(lines):
        ln = lines[i]
        if ln.startswith("- ") or ln == "-":
            first = ln[2:] if ln.startswith("- ") else ""
            block = ["  " + first] if first.strip() else []
            i += 1
            while i < len(lines) and not (lines[i].startswith("- ") or lines[i] == "-"):
                block.append(lines[i])
                i += 1
            if len(block) == 1 and ":" not in block[0]:
                items.append(_value(block[0]))
            else:
                base = min(_indent(b) for b in block) if block else 0
                items.append(_parse_map([b[base:] for b in block], 0)[0])
        else:
            i += 1
    return items


# ---------------------------------------------------------------- writing
_SAFE = re.compile(r"^[\wЀ-ӿ .,/()@+\-]*$")


def _dump_scalar(v) -> str:
    if v is None:
        return "null"
    if v is True:
        return "true"
    if v is False:
        return "false"
    if isinstance(v, (int, float)):
        return repr(v) if isinstance(v, float) else str(v)
    s = str(v)
    if (
        s == ""
        or not _SAFE.match(s)
        or s.lower() in ("true", "false", "yes", "no", "null", "~")
        or re.fullmatch(r"-?\d+(\.\d+)?", s)
        or s.startswith(("-", " "))
        or s.endswith(" ")
    ):
        return json.dumps(s, ensure_ascii=False)
    return s


def _dump_item(v) -> str:
    out = _dump_scalar(v)
    if isinstance(v, str) and not out.startswith('"') and any(c in v for c in ",[]#"):
        out = json.dumps(v, ensure_ascii=False)
    return out


def _dump_map(d: dict, indent: str = "") -> list[str]:
    out = []
    for k, v in d.items():
        if isinstance(v, list):
            out.append(f"{indent}{k}: [" + ", ".join(_dump_item(x) for x in v) + "]")
        elif isinstance(v, str) and "\n" in v:
            out.append(f"{indent}{k}: |")
            out.extend(f"{indent}  {line}" for line in v.splitlines())
        else:
            out.append(f"{indent}{k}: {_dump_scalar(v)}")
    return out


def dumps(obj) -> str:
    if isinstance(obj, list):
        lines = []
        for item in obj:
            if isinstance(item, dict):
                m = _dump_map(item, "  ")
                if m:
                    m[0] = "- " + m[0][2:]
                lines.extend(m)
                lines.append("")
            else:
                lines.append("- " + _dump_scalar(item))
        return "\n".join(lines).rstrip() + "\n"
    if isinstance(obj, dict):
        return "\n".join(_dump_map(obj)) + "\n"
    return _dump_scalar(obj) + "\n"


# ---------------------------------------------------------------- frontmatter
def split_frontmatter(text: str) -> tuple[dict, str]:
    if not text.startswith("---"):
        return {}, text
    parts = text.split("\n---", 1)
    if len(parts) < 2:
        return {}, text
    head = parts[0][3:]
    body = parts[1].split("\n", 1)[1] if "\n" in parts[1] else ""
    return (loads(head) or {}), body


def join_frontmatter(meta: dict, body: str) -> str:
    return "---\n" + dumps(meta) + "---\n" + body.lstrip("\n")
