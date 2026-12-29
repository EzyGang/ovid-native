import json
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, cast

from lark import Lark, Token, Tree, UnexpectedCharacters, UnexpectedToken

from ovid_native import _native
from ovid_native.workspace.errors import WorkspacePatchError


HASHLINE_GRAMMAR = r"""
start: _NL* (_envelope+ | section+)
_envelope: "*** Begin Patch" _NL section+ "*** End Patch" _NL*
section: header _NL statement* _NL*
header: HEADER
?statement: put_body | put_register | cut | remove | move
put_body: "PUT" _WS locator ":" _NL body+
put_register: "PUT" _WS locator (_WS REGISTER)? _NL
cut: "CUT" _WS cut_locator (_WS REGISTER)? _NL
remove: "REM" _NL
move: "MV" _WS destination _NL
?locator: line | range | block | before | after_block | after | beginning | ending
?cut_locator: line | range | block
line: LINE_HASH                       -> single_line
range: LINE_HASH ".=" LINE_HASH      -> inclusive_range
block: LINE_HASH "*"                  -> syntax_block
before: "<" LINE_HASH                 -> before_line
after_block: ">" LINE_HASH "*"       -> after_syntax_block
after: ">" LINE_HASH                  -> after_line
beginning: "<^"                       -> beginning
ending: ">$"                          -> ending
body: BODY _NL
destination: JSON_STRING | DEST
HEADER: /\[[^\r\n]+\#[0-9A-Fa-f]{4}\]/
LINE_HASH: /[1-9][0-9]*(?::[0-9A-Fa-f]{2})?/
REGISTER: /@[A-Za-z0-9_][A-Za-z0-9_-]{0,63}/
BODY: /\+[^\r\n]*/
DEST: /(?:\\.|[^\s\r\n])+/
JSON_STRING: /"(?:\\.|[^"\\])*"/
_WS: /[ \t]+/
_NL: /\r?\n/
"""
HASHLINE_EXAMPLES: tuple[str, ...] = (
    '*** Begin Patch\n'
    '[src/app.py#1A2B]\n'
    'PUT 12:3F.=13:A0:\n'
    '+    return compute(value)\n'
    'PUT >20:9C:\n'
    "+    log.debug('done')\n"
    '*** End Patch\n',
    '*** Begin Patch\n'
    '[src/util.py#3C4D]\n'
    'CUT 5:1E.=8:B2 @helper\n'
    'PUT <30:7F @helper\n'
    'MV src/helpers.py\n'
    '*** End Patch\n',
)
_PARSER = Lark(HASHLINE_GRAMMAR, parser='lalr', lexer='contextual')
_MAX_INPUT_BYTES = 1024 * 1024
_MAX_OPERATIONS = 1024


@dataclass(frozen=True, slots=True)
class _Locator:
    kind: str
    start: int | None = None
    start_hash: str | None = None
    end: int | None = None
    end_hash: str | None = None


# One edit is parsed for its access check and again to apply it, so the cache keeps the last input. The result has only
# immutable values, because its callers share it.
@lru_cache(maxsize=1)
def parse_hashline(value: str) -> tuple[_native.NativeHashlineSection, ...]:
    if len(value.encode()) > _MAX_INPUT_BYTES:
        raise WorkspacePatchError('Hashline input exceeds the 1048576-byte limit')

    try:
        document = _PARSER.parse(value)
    except (UnexpectedToken, UnexpectedCharacters) as error:
        raise _build_parse_error(value, error) from error

    sections = [_parse_section(cast(Tree[Any], child)) for child in document.children]
    operation_count = sum(len(section[2]) for section in sections)
    if operation_count > _MAX_OPERATIONS:
        raise WorkspacePatchError(f'Hashline input exceeds the {_MAX_OPERATIONS}-operation limit')
    merged: dict[str, _native.NativeHashlineSection] = {}
    for path, tag, operations in sections:
        _, first_tag, first_operations = merged.get(path, (path, tag, ()))
        if first_tag != tag:
            raise WorkspacePatchError(
                f'Hashline input has sections of {path} with the tags {first_tag} and {tag}. '
                'Put all statements for this file in one section with the newest tag.'
            )
        merged[path] = (path, tag, (*first_operations, *operations))
    return tuple(merged.values())


def _build_parse_error(value: str, error: UnexpectedToken | UnexpectedCharacters) -> WorkspacePatchError:
    names = set(error.expected if isinstance(error, UnexpectedToken) else error.allowed)
    lines = [line.rstrip('\r')[:120] for line in value.split('\n')]
    if names == {'BODY'}:
        # lark reports the token after the statement, except at the end of input, where it reports the statement.
        line = error.line - 1 if error.column == 1 else error.line
        return WorkspacePatchError(
            f'Malformed Hashline input at line {line}: a PUT that ends with a colon needs + body rows. Write each new '
            'line as a row that starts with +. To delete lines, use CUT. To paste a register, write the PUT with no '
            f'colon. Line {line}: {lines[line - 1]}'
        )

    labels = {terminal.name: terminal.pattern.value for terminal in _PARSER.terminals} | {
        'HEADER': '[path#TAG]',
        'LINE_HASH': 'LINE:hh',
        'REGISTER': '@name',
        'BODY': '+body',
        'DEST': 'destination',
        'JSON_STRING': 'destination',
        '_WS': 'space',
        '_NL': 'newline',
        '$END': 'end of input',
        '<END-OF-FILE>': 'end of input',
    }
    expected = ', '.join(sorted({labels.get(name, name) for name in names}))
    return WorkspacePatchError(
        f'Malformed Hashline input at line {error.line}, column {error.column}: expected one of {expected}. '
        f'Line {error.line}: {lines[error.line - 1]}'
    )


def _parse_section(tree: Tree[Any]) -> _native.NativeHashlineSection:
    header = cast(Tree[Any], tree.children[0])
    path, tag = _parse_header(cast(Token, header.children[0]))
    operations = tuple(_parse_operation(cast(Tree[Any], child)) for child in tree.children[1:])
    return path, tag, operations


def _parse_header(token: Token) -> tuple[str, str]:
    inner = str(token)[1:-1]
    path_value, tag = inner.rsplit('#', 1)
    path = _unescape(path_value, kind='header path')
    return path, tag.upper()


def _parse_operation(tree: Tree[Any]) -> _native.NativeHashlineOperation:
    kind = str(tree.data)
    if kind == 'remove':
        return _build_native_operation('remove')
    if kind == 'move':
        destination = _parse_destination(cast(Tree[Any], tree.children[0]))
        return _build_native_operation('move', destination=destination)

    locator = _parse_locator(cast(Tree[Any], tree.children[0]))
    if kind == 'put_body':
        body = tuple(str(cast(Tree[Any], child).children[0])[1:] for child in tree.children[1:])
        return _build_native_operation(locator.kind, locator=locator, body=body)
    register = _parse_register(cast(Token, tree.children[1])) if len(tree.children) > 1 else None
    operation_kind = f'cut_{locator.kind.removeprefix("put_")}' if kind == 'cut' else locator.kind
    return _build_native_operation(operation_kind, locator=locator, register=register)


def _parse_locator(tree: Tree[Any]) -> _Locator:
    kind = str(tree.data)
    if kind == 'beginning':
        return _Locator(kind='put_begin')
    if kind == 'ending':
        return _Locator(kind='put_end')

    start, start_hash = _parse_line_hash(cast(Token, tree.children[0]))
    if kind == 'single_line':
        return _Locator('put_range', start, start_hash, start, start_hash)
    if kind == 'inclusive_range':
        end, end_hash = _parse_line_hash(cast(Token, tree.children[1]))
        return _Locator('put_range', start, start_hash, end, end_hash)
    kinds = {
        'syntax_block': 'put_block',
        'before_line': 'put_before',
        'after_line': 'put_after',
        'after_syntax_block': 'put_after_block',
    }
    return _Locator(kinds[kind], start, start_hash)


def _build_native_operation(
    kind: str,
    *,
    locator: _Locator | None = None,
    body: tuple[str, ...] = (),
    register: str | None = None,
    destination: str | None = None,
) -> _native.NativeHashlineOperation:
    locator = locator or _Locator(kind)
    return (
        kind,
        locator.start,
        locator.start_hash,
        locator.end,
        locator.end_hash,
        body,
        register,
        destination,
    )


def _parse_line_hash(token: Token) -> tuple[int, str | None]:
    line, _, short_hash = str(token).partition(':')
    return int(line), short_hash.upper() or None


def _parse_register(value: Token) -> str:
    return str(value)[1:]


def _parse_destination(tree: Tree[Any]) -> str:
    value = str(cast(Token, tree.children[0]))
    if value.startswith('"'):
        try:
            decoded = json.loads(value)
        except json.JSONDecodeError as error:
            raise WorkspacePatchError('Malformed Hashline move destination') from error
        return decoded
    return _unescape(value, kind='move destination')


def _unescape(value: str, *, kind: str) -> str:
    result: list[str] = []
    index = 0
    while index < len(value):
        if value[index] != '\\':
            result.append(value[index])
            index += 1
            continue
        if index + 1 == len(value) or value[index + 1] not in ('\\', ']', '['):
            raise WorkspacePatchError(f'Hashline {kind} contains an invalid escape')
        result.append(value[index + 1])
        index += 2
    return ''.join(result)
