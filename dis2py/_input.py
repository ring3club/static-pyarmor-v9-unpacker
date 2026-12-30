"""Normalise les différentes représentations de dis en blocs indépendants."""

import dis
import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from io import StringIO
from types import CodeType, FunctionType, MethodType

from ._marshal311 import Code, looks_like_code, read_codes

Source = str | bytes | bytearray | CodeType | FunctionType | MethodType | Iterable[dis.Instruction]


@dataclass(frozen=True)
class Op:
    name: str
    arg: int
    value: str
    address: str


# Avant 3.13, le dernier nombre avant l'opcode est l'offset. À partir
# de 3.13, les sauts utilisent des étiquettes L1, L2, etc.
_LINE = re.compile(
    r"(?P<prefix>(?:(?:\d+|-->|>>|L\d+:)\s+)*)"
    r"(?P<name>[A-Z][A-Z_0-9]+)(?:\s+(?P<arg>\d+))?(?:\s+\((?P<value>.*)\))?"
)


def _symbolic_name(name: str, arg: int) -> str:
    """Noms de substitution quand dis ne dispose pas des tables de l'objet code."""
    if name in {"LOAD_FAST_LOAD_FAST", "LOAD_FAST_BORROW_LOAD_FAST_BORROW"}:
        return f"local_{arg >> 4}, local_{arg & 15}"
    if name in {"LOAD_FAST", "LOAD_FAST_CHECK", "LOAD_FAST_BORROW", "STORE_FAST"}:
        return f"local_{arg}"
    if name in {"LOAD_DEREF", "LOAD_CLASSDEREF", "STORE_DEREF"}:
        return f"deref_{arg}"
    if name in {"LOAD_NAME", "STORE_NAME", "LOAD_GLOBAL", "STORE_GLOBAL",
                "LOAD_ATTR", "STORE_ATTR", "LOAD_METHOD"}:
        # Le bit faible de ces deux opcodes est un indicateur d'appel.
        if ((name == "LOAD_GLOBAL" and sys.version_info >= (3, 11))
                or (name == "LOAD_ATTR" and sys.version_info >= (3, 12))):
            arg >>= 1
        return f"name_{arg}"
    return ""


_PYARMOR_CALL = re.compile(r"\'?__pyarmor_(?:enter|exit)_\d+__\'?$")


def _strip_pyarmor(ops: list[Op]) -> list[Op]:
    """Retire les appels __pyarmor_enter__/__pyarmor_exit__ insérés par PyArmor.

    Chaque instrumentation suit la forme ::

        PUSH_NULL LOAD_CONST '__pyarmor_enter_N__' LOAD_CONST b'...'
        BUILD_TUPLE 1 CALL_FUNCTION_EX 0 [NOP...] POP_TOP

    Le résultat de l'appel est toujours déballagé par POP_TOP, donc la séquence
    entière peut disparaître sans affecter la pile symbolique.
    """
    result = list(ops)
    i = 0
    while i < len(result):
        if result[i].name != "LOAD_CONST" or not _PYARMOR_CALL.match(result[i].value):
            i += 1
            continue
        start = i - 1 if i and result[i - 1].name == "PUSH_NULL" else i
        # Les NOP insérés par PyArmor parsèment les opérandes de l'appel.
        j = i + 1
        while j < len(result):
            name = result[j].name
            if name in {"LOAD_CONST", "BUILD_TUPLE", "CALL_FUNCTION_EX", "NOP"}:
                j += 1
                continue
            break
        if j >= len(result) or result[j].name != "POP_TOP":
            i += 1
            continue
        del result[start:j + 1]
        i = start
    return _strip_finally(result)


def _strip_finally(ops: list[Op]) -> list[Op]:
    """Retire le try/finally de PyArmor qui appelle __pyarmor_exit__ à la sortie.

    PyArmor encapsule chaque corps dans un gestionnaire final dont seule la
    notification interestellaire dépend. Un POP_EXCEPT le distingue d'un vrai
    gestionnaire d'exception source.
    """
    if not any(op.name == "PUSH_EXC_INFO" for op in ops):
        return ops
    if not any(op.name == "POP_EXCEPT" for op in ops):
        return ops
    start = next(i for i, op in enumerate(ops) if op.name == "PUSH_EXC_INFO")
    return ops[:start]


def _read_text(text: str, metadata: Code | None = None):
    title, ops = "", []
    exceptions = False
    for number, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        if line.startswith("Disassembly of ") and line.endswith(":"):
            if ops:
                yield title, ops
            title, ops, exceptions = line[15:-1], [], False
            continue
        if line == "ExceptionTable:":
            exceptions = True
        if exceptions:
            continue
        match = _LINE.fullmatch(line)
        if not match:
            raise ValueError(f"Ligne {number} du désassemblage invalide : {line}")
        prefix, name, arg, value = match.groups()
        tokens = prefix.split()
        label = next((t[:-1] for t in tokens if t.endswith(":")), None)
        address = label or (tokens[-1] if tokens else "")
        if name in {"LOAD_CONST", "RETURN_CONST"} and arg is None and not value:
            raise ValueError(f"Ligne {number} : indice de constante manquant.")
        index = int(arg or 0)
        if metadata is not None:
            value = metadata.operand(name, index, value or "")
        elif value is None and arg is not None:
            value = _symbolic_name(name, index)
        ops.append(Op(name, index, value or "", address))
    if ops:
        yield title, ops


def _read_instructions(items, code):
    for item in items:
        if not isinstance(item, dis.Instruction):
            raise TypeError("Chaque instruction doit être un objet dis.Instruction.")
        value = item.argrepr
        if item.opname == "KW_NAMES" and code is not None:
            value = repr(code.co_consts[item.arg])
        elif "JUMP" in item.opname or item.opname == "FOR_ITER":
            value = f"to {item.argval}"
        yield Op(item.opname, item.arg or 0, value, str(item.offset))


def _read_bytes(data: bytes | bytearray, metadata: Code | None = None):
    if len(data) % 2:
        raise ValueError("Bytecode CPython tronqué : une instruction occupe deux octets.")
    output = StringIO()
    try:
        dis.dis(data, file=output)
    except (IndexError, KeyError) as exc:
        raise ValueError("Bytecode CPython invalide.") from exc
    for _, ops in _read_text(output.getvalue(), metadata):
        signature = metadata.signature() if metadata is not None else ()
        yield metadata.qualname if metadata else "", _strip_pyarmor(ops), signature


def sections(source: Source):
    if source is None:
        raise TypeError("dis.dis() renvoie None. Utilisez dis.Bytecode(f).dis() ou passez f.")
    if isinstance(source, (bytes, bytearray)):
        if looks_like_code(source):
            for record in read_codes(source):
                yield from _read_bytes(record.data, record)
        else:
            yield from _read_bytes(source)
        return
    if isinstance(source, str):
        yield from ((title, _strip_pyarmor(ops), ()) for title, ops in _read_text(source))
        return
    if isinstance(source, (FunctionType, MethodType)):
        source = source.__code__
    code = source if isinstance(source, CodeType) else None
    if code is not None:
        source = dis.get_instructions(code)
    elif isinstance(source, dis.Bytecode):
        code = source.codeobj
    elif not isinstance(source, Iterable):
        raise TypeError("Entrée attendue : texte de dis, bytecode brut, fonction, code ou instructions.")
    ops = _strip_pyarmor(list(_read_instructions(source, code)))
    if ops:
        signature = tuple(code.co_varnames[:code.co_argcount]) if code is not None else ()
        yield "", ops, signature
