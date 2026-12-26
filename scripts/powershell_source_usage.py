"""Prove read/display statements in the play-session hook's PowerShell subset."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterator


TOKEN = re.compile(
    r"(?P<space>[ \t\r]+)|(?P<comment>#[^\n]*)|"
    r"(?P<string>'(?:''|[^'])*'|\"(?:`.|[^\"`])*\")|"
    r"(?P<variable>\$[a-z_]\w*)|(?P<number>\d+)|"
    r"(?P<operator>\.\.(?![/\\])|::|\+\+|&&|\|\|)|"
    r"(?P<word>-[a-z][\w-]*|(?:[a-z]:[/\\])?[a-z_.\/\\][\w./\\-]*)|"
    r"(?P<symbol>.)|(?P<newline>\n)",
    re.I,
)
ASSIGNMENT = re.compile(r"\$[a-z_]\w*[ \t]*=", re.I)
PATH = re.compile(r"(?:[a-z]:[/\\])?(?![/\\]{2})[\w./\\ -]+", re.I)
UNSAFE_IN_STANDALONE_STRING = frozenset("\u2018\u2019\u201a\u201b\u201c\u201d\u201e\u201f\n\r`")
OPEN = {"(": ")", "[": "]", "{": "}"}
CLOSE = frozenset(OPEN.values())
READERS = {"get-content", "gc", "cat", "type"}
FILTERS = {"select-object", "select"}
ITERATORS = {"foreach-object", "foreach", "%"}
OUTPUT = {"write-output", "echo", "out-host", "out-string"}
COMMAND_CHANGES = {"set-alias", "new-alias", "remove-alias", "sal", "nal", "function", "filter", "import-module"}
PROVIDER_WRITES = {"set-item", "new-item", "remove-item", "rename-item", "copy-item", "move-item", "clear-item",
                   "si", "ni", "ri", "rni", "cpi", "mi", "cli"}
COMMAND_BOUNDARY = {";", "\n", "|", "||", "&&", "=", "&", ".", "{", "("}


@dataclass(frozen=True, slots=True)
class Token:
    text: str
    kind: str
    start: int
    end: int
    depth: int

    @property
    def value(self) -> str:
        return self.text.casefold()


@dataclass(frozen=True, slots=True)
class Proof:
    start: int
    end: int
    name: str = ""
    path: str = ""


def _tokens(source: str) -> list[Token]:
    tokens: list[Token] = []
    stack: list[str] = []
    for found in TOKEN.finditer(source):
        kind, text = found.lastgroup, found[0]
        if kind in ("space", "comment"):
            continue
        if kind == "symbol" and (text in {"'", '"'} or text in UNSAFE_IN_STANDALONE_STRING):
            return []  # Unsupported quoting must not split the outer command into proven statements.
        if kind == "symbol" and text in CLOSE:
            if not stack or stack.pop() != text:
                return []
        tokens.append(Token(text, kind, found.start(), found.end(), len(stack)))
        if kind == "symbol" and text in OPEN:
            stack.append(OPEN[text])
    return [] if stack else tokens


def _statements(tokens: list[Token]) -> Iterator[list[Token]]:
    start = 0
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token.depth or token.text not in (";", "\n"):
            index += 1
            continue
        after = index + 1
        if token.text == "\n":
            while after < len(tokens) and tokens[after].text == "\n":
                after += 1
            if (index > start and tokens[index - 1].text == "|") or (after < len(tokens) and tokens[after].text == "|"):
                index = after
                continue
        if index > start:
            yield tokens[start:index]
        start = index = after
    if start < len(tokens):
        yield tokens[start:]


def _chunks(tokens: list[Token], separator: str, depth: int) -> list[list[Token]]:
    parts: list[list[Token]] = [[]]
    for token in tokens:
        if token.text == separator and token.depth == depth:
            parts.append([])
        else:
            parts[-1].append(token)
    return parts


def _string(token: Token) -> str | None:
    if token.kind != "string" or any(char in UNSAFE_IN_STANDALONE_STRING for char in token.text):
        return None
    if token.text.startswith('"') and "$" in token.text:
        return None
    return token.text[1:-1].replace("''", "'")


def _path(token: Token) -> str | None:
    path = _string(token) if token.kind == "string" else token.text if token.kind == "word" else None
    return path if path and not path.startswith("-") and PATH.fullmatch(path) else None


def _wrapped(tokens: list[Token], opening: str) -> bool:
    return (len(tokens) >= 2 and tokens[0].text == opening and tokens[-1].text == OPEN[opening]
            and all(token.depth > tokens[0].depth for token in tokens[1:-1]))


def _numeric(tokens: list[Token], indices: frozenset[str]) -> bool:
    if _wrapped(tokens, "("):
        tokens = tokens[1:-1]
    return (len(tokens) % 2 == 1 and all(token.kind == "number" or token.value in indices for token in tokens[::2])
            and all(token.text in {"..", "+", "-"} for token in tokens[1::2]))


def _operand(tokens: list[Token], indices: frozenset[str]) -> bool:
    if _numeric(tokens, indices):
        return True
    if not tokens or tokens[0].kind != "variable":
        return False
    return len(tokens) == 1 or (_wrapped(tokens[1:], "[") and _numeric(tokens[2:-1], indices))


def _expression(tokens: list[Token], indices: frozenset[str] = frozenset()) -> bool:
    if _operand(tokens, indices):
        return True
    if len(tokens) < 3 or _string(tokens[0]) is None or tokens[1].value != "-f":
        return False
    return all(_operand(part, indices) for part in _chunks(tokens[2:], ",", tokens[1].depth))


def _read_path(tokens: list[Token]) -> str | None:
    if _wrapped(tokens, "("):
        tokens = tokens[1:-1]
    if not tokens:
        return None
    if [token.value for token in tokens[:6]] == ["[", "system.io.file", "]", "::", "readalllines", "("]:
        return _path(tokens[6]) if len(tokens) == 8 and tokens[7].text == ")" else None
    if tokens[0].value not in READERS or tokens[0].kind != "word":
        return None
    if any(left.end == right.start for left, right in zip(tokens, tokens[1:])):
        return None  # Mixed or concatenated command arguments are outside the subset.
    args = iter(tokens[1:])
    path = None
    options = set()
    for token in args:
        option = token.value
        if option not in {"-path", "-literalpath", "-encoding", "-raw", "-totalcount", "-tail", "-readcount"}:
            if path is not None or (path := _path(token)) is None:
                return None
            continue
        if option in options:
            return None
        options.add(option)
        if option == "-raw":
            continue
        value = next(args, None)
        if value is None:
            return None
        if option in ("-path", "-literalpath"):
            if path is not None or (path := _path(value)) is None:
                return None
        elif option == "-encoding":
            if not re.fullmatch(r"[a-z0-9_-]+", _string(value) or value.text, re.I):
                return None
        elif value.kind != "number":
            return None
    return path


def _display_loop(tokens: list[Token]) -> bool:
    brace = next((i for i, token in enumerate(tokens) if token.depth == 0 and token.text == "{"), None)
    if brace is None or not _wrapped(tokens[1:brace], "(") or not _wrapped(tokens[brace:], "{"):
        return False
    head = tokens[2:brace - 1]
    if not head or head[0].kind != "variable":
        return False
    index = head[0].value
    if tokens[0].value == "foreach":
        valid = len(head) > 2 and head[1].value == "in" and _numeric(head[2:], frozenset())
    else:
        parts = _chunks(head, ";", 1)
        valid = (len(parts) == 3 and all(parts) and len(parts[0]) == len(parts[1]) == 3 and len(parts[2]) == 2
                 and parts[0][1].text == "=" and parts[0][2].kind == "number"
                 and parts[1][0].value == index and parts[1][1].value in {"-le", "-lt"} and parts[1][2].kind == "number"
                 and [part.value for part in parts[2]] in ([index, "++"], ["++", index]))
    body = [token for token in tokens[brace + 1:-1] if token.kind != "newline"]
    return valid and _expression(body, frozenset({index}))


def _pipeline_display(tokens: list[Token]) -> bool:
    parts = _chunks([token for token in tokens if token.kind != "newline"], "|", 0)
    if not all(parts):
        return False
    head = parts[0]
    if not (_expression(head) or (head[0].value in OUTPUT and _expression(head[1:]))):
        return False
    for stage in parts[1:]:
        command, args = stage[0].value, stage[1:]
        if command in FILTERS and args and len(args) % 2 == 0 and all(
                flag.value in {"-first", "-last", "-skip"} and number.kind == "number"
                for flag, number in zip(args[::2], args[1::2])):
            continue
        if command in ITERATORS and _wrapped(args, "{") and _expression(args[1:-1], frozenset({"$_"})):
            continue
        if command in OUTPUT and not args:
            continue
        return False
    return True


def _changes_resolution(tokens: list[Token]) -> bool:
    for index, token in enumerate(tokens):
        before = tokens[index - 1].text if index else ";"
        if before not in COMMAND_BOUNDARY:
            continue
        command = token.text if token.kind == "word" else _string(token) if before in {"&", "."} else None
        if command:
            name = re.split(r"[/\\]", command)[-1].casefold()
            if name in COMMAND_CHANGES or name in PROVIDER_WRITES:
                return True  # A provider write can also target an alias or function through a variable.
    return False


def prove(source: str) -> Iterator[Proof]:
    """Yield only complete literal reads and passive outputs."""
    if not ASSIGNMENT.search(source):
        return
    tokens = _tokens(source)
    if _changes_resolution(tokens):
        return  # Changed command resolution is outside the proof.
    for statement in _statements(tokens):
        if len(statement) >= 3 and statement[0].kind == "variable" and statement[1].text == "=":
            if path := _read_path(statement[2:]):
                yield Proof(statement[0].start, statement[-1].end, statement[0].value[1:], path)
            continue
        display = _display_loop if statement[0].value in {"for", "foreach"} else _pipeline_display
        if display(statement):
            yield Proof(statement[0].start, statement[-1].end)
