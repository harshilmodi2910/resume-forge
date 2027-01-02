"""Change values in a YAML file with ruamel.yaml, which keeps comments, order and quotes.

A check on top compares the result with the old text line by line. If anything but the changed values
would be different, nothing is saved. The rest of the program reads the file with PyYAML, so the new
values are checked with that too."""
from __future__ import annotations

import copy
import io
import re
from collections import Counter
from difflib import SequenceMatcher

import yaml
from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq
from ruamel.yaml.error import CommentMark, YAMLError
from ruamel.yaml.scalarstring import DoubleQuotedScalarString
from ruamel.yaml.tokens import CommentToken

REMOVE = object()               # in place of a value: take the key out
INDENTS = ((4, 2), (2, 0))      # how a file writes "- item" under its key


class EditError(ValueError):
    pass


def set_values(text: str, changes: dict[tuple, object]) -> str:
    """The text with each path, such as ("projects", "total"), set to its new value."""
    old = yaml.safe_load(text) or {}
    want = copy.deepcopy(old)
    for path, value in changes.items():
        _expect(want, path, value)
    if want == old:
        return text
    body = text if text.endswith("\n") or not text else text + "\n"
    if not old:                                         # empty, or only notes
        return body + _dump(_styled(want), INDENTS[0])
    try:
        indent = _indent(body)
        data = _yaml(indent).load(body)
        for path in changes:
            _apply(data, old, want, path)
        new = _dump(data, indent)
    except (YAMLError, KeyError, IndexError, TypeError, AttributeError) as e:
        raise EditError(f"The file could not be changed safely ({type(e).__name__}). Nothing was changed.") from None
    _check(body, new, want, changes)
    return new if text.endswith("\n") else new[:-1]


def _yaml(indent) -> YAML:
    y = YAML()
    y.preserve_quotes, y.width = True, 1_000_000
    y.indent(mapping=2, sequence=indent[0], offset=indent[1])
    return y


def _dump(data, indent) -> str:
    out = io.StringIO()
    _yaml(indent).dump(data, out)
    return out.getvalue()


def _indent(text: str):
    """The way of writing lists that gives back exactly this file when nothing is changed."""
    line = 0
    for indent in INDENTS:
        new = _dump(_yaml(indent).load(text), indent)
        if new == text:
            return indent
        a, b = text.splitlines(), new.splitlines()
        line = max(line, next((n for n, (x, y) in enumerate(zip(a, b), 1) if x != y), len(b) + 1))
    raise EditError(f"Saving would also change line {line} of the file, which you did not edit, so nothing was saved. If a list there "
                    "goes over several lines in [ ], write it with one item per line.")


def _expect(data: dict, path: tuple, value) -> None:
    for k in path[:-1]:
        if data.get(k) is None:
            if value is REMOVE:
                return
            data[k] = {}
        data = data[k]
    if value is REMOVE:
        data.pop(path[-1], None)
    else:
        data[path[-1]] = copy.deepcopy(value)


def _styled(value, flow: bool = False):
    """The value as this file writes it: lists on one line, and quotes where PyYAML needs them."""
    if isinstance(value, str):
        try:
            plain = yaml.safe_load(value) == value and yaml.safe_load(f"[{value}]") == [value]
        except yaml.YAMLError:
            plain = False
        return value if plain else DoubleQuotedScalarString(value)
    if isinstance(value, list):
        out = CommentedSeq(_styled(x, True) for x in value)
        out.fa.set_flow_style()
        return out
    if isinstance(value, dict):
        out = CommentedMap((_styled(k), _styled(v, flow)) for k, v in value.items())
        if flow or not value:
            out.fa.set_flow_style()
        return out
    return value


# ------------------------------------------------------------------ changing the loaded file

def _apply(data, old, want, path: tuple) -> None:
    """Go down to the change, or to the first part of the path that is new or gone."""
    for k in path[:-1]:
        if k not in want or not old.get(k) or not want[k]:
            return _set(data, k, old.get(k), want.get(k, REMOVE))
        data, old, want = data[k], old[k], want[k]
    _set(data, path[-1], old.get(path[-1]), want.get(path[-1], REMOVE))


def _set(data, key, old, new) -> None:
    if new is REMOVE:
        if key in data:
            _remove(data, key)
    elif key not in data:
        last = next(reversed(data), None)
        below = _take(data, last) if last is not None else ""
        data[key] = _styled(new, _flow(data))
        _give(data, key, below)
    elif old == new and type(old) is type(new):
        return
    elif isinstance(old, list) and isinstance(new, list) and old and new:
        _list(data[key], old, new)
    elif isinstance(old, dict) and isinstance(new, dict) and old and new:
        for k in [*(k for k in old if k not in new), *new]:
            _set(data[key], k, old.get(k), new.get(k, REMOVE))
    else:
        below = _take(data, key) if _block(data[key]) else ""
        data[key] = _styled(new, _flow(data))
        _give(data, key, below)


def _list(items, old: list, new: list) -> None:
    """Only the items that differ, from the last to the first, so that the earlier places hold."""
    a, b = [repr(x) for x in old], [repr(x) for x in new]
    for op, i, i2, j, j2 in reversed(SequenceMatcher(None, a, b, autojunk=False).get_opcodes()):
        if op == "equal":
            continue
        both = min(i2 - i, j2 - j)
        for n in range(j + both, j2):
            at = i + both + n - j - both
            below = _take(items, at - 1) if at else ""
            items.insert(at, _styled(new[n], True))
            _give(items, at, below)
        for n in reversed(range(i + both, i2)):
            _remove(items, n)
        for n in range(both):
            if isinstance(old[i + n], list) and isinstance(new[j + n], list) and old[i + n] and new[j + n]:
                _list(items[i + n], old[i + n], new[j + n])
            else:
                items[i + n] = _styled(new[j + n], True)


# ruamel.yaml keeps the comment above an item with the item before it. So when an item comes or goes, the
# comment lines below its neighbor are taken and given to the item that now stands there.

def _flow(node) -> bool:
    return bool(node.fa.flow_style())


def _block(value) -> bool:
    return isinstance(value, (CommentedMap, CommentedSeq)) and bool(value) and not _flow(value)


def _slot(node) -> int:
    return 0 if isinstance(node, CommentedSeq) else 2


def _last(node, key):
    """Where the last line of this value is."""
    while _block(node[key]):
        node = node[key]
        key = len(node) - 1 if isinstance(node, CommentedSeq) else next(reversed(node))
    return node, key


def _take(node, key) -> str:
    node, key = _last(node, key)
    slots = node.ca.items.get(key)
    token = slots[_slot(node)] if slots else None
    if token is None or _flow(node):
        return ""
    own, end, below = token.value.partition("\n")
    if not below:
        return ""
    if own:
        token.value = own + "\n"
    else:
        slots[_slot(node)] = None
        if not any(slots):
            del node.ca.items[key]
        value = node[key]
        if isinstance(value, (CommentedMap, CommentedSeq)) and value.ca.comment:
            value.ca.comment[0] = None
    return below


def _give(node, key, below: str) -> None:
    if not below:
        return
    node, key = _last(node, key)
    slots = node.ca.items.setdefault(key, [None] * 4)
    token = slots[_slot(node)]
    if token is None:
        slots[_slot(node)] = CommentToken("\n" + below, CommentMark(0), None)
    else:
        token.value = token.value.rstrip("\n") + "\n" + below if token.value.strip("\n") else token.value + below


def _remove(node, key) -> None:
    keys = list(range(len(node))) if isinstance(node, CommentedSeq) else list(node)
    at = keys.index(key)
    below = _take(node, key)
    above = (node.ca.items.get(key) or [None, None])[1] or []       # kept with the key itself in some places
    del node[key]
    if at:
        _give(node, keys[at - 1], "".join(t.value for t in above) + below)
    elif below or above:
        raise EditError("Saving would lose a comment in the file, so nothing was saved.")


# ------------------------------------------------------------------ the check

def _check(old: str, new: str, want: dict, changes: dict) -> None:
    refused = "Saving would also change other lines of the file, so nothing was saved."
    try:
        if (yaml.safe_load(new) or {}) != want:
            raise EditError(refused)
    except yaml.YAMLError:
        raise EditError(refused) from None
    a, b = _outside(old, changes), _outside(new, changes)
    if a != b:
        raise EditError(refused)
    before, after = _notes(old), _notes(new)
    if Counter(n for n, _ in before) - Counter(n for n, _ in after):
        raise EditError("Saving would lose a comment in the file, so nothing was saved.")
    # A comment still stands above the same line, or above a new one at the same depth. When that line is
    # gone, it may stand anywhere.
    left = set(new.split("\n"))
    for (note, line), (_, now) in zip(before, after):
        if line != now and line in left and len(line) - len(line.lstrip()) != len(now) - len(now.lstrip()):
            raise EditError("Saving would move a comment in the file, so nothing was saved.")


def _notes(text: str) -> list[tuple[str, str]]:
    """Each comment line, with the next line that is not one."""
    lines = [x for x in text.split("\n") if x.strip()]
    return [(x, next((y for y in lines[n + 1:] if not y.lstrip().startswith("#")), "")) for n, x in enumerate(lines) if x.lstrip().startswith("#")]


def _outside(text: str, changes: dict) -> list[str]:
    """The lines that hold none of the changed values, without comment lines and empty ones."""
    lines, root = text.split("\n"), yaml.compose(text, Loader=yaml.SafeLoader)
    gone = set()
    for path in changes:
        node = root
        for depth, k in enumerate(path):
            hit = next(((a, b) for a, b in node.value if yaml.safe_load(text[a.start_mark.index:a.end_mark.index]) == k), None) \
                if isinstance(node, yaml.MappingNode) else None
            if hit is None:
                if depth and not (isinstance(node, yaml.MappingNode) and node.value and not node.flow_style):
                    gone |= set(range(key.start_mark.line, node.end_mark.line + 1))         # {} or empty: its own line changes
                break
            key, node = hit
        else:
            last = node.end_mark.line
            if isinstance(node, yaml.CollectionNode) and not node.flow_style:
                last -= 1                               # PyYAML ends these at the next key
            gone |= set(range(key.start_mark.line, last + 1))
    parents = {path[:n] for path in changes for n in range(1, len(path))}
    out = [x for n, x in enumerate(lines) if n not in gone and x.strip() and not x.lstrip().startswith("#")]
    names = {str(p[-1]) for p in parents}
    return [x for x in out if x.split(":")[0].strip().strip("\"'") not in names or not re.fullmatch(r"[^#]*:\s*(\{\})?\s*", x)]
