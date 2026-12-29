"""Normalise les différentes représentations de dis en blocs indépendants."""

import dis
import re
from collections.abc import Iterable
from dataclasses import dataclass
from types import CodeType, FunctionType, MethodType

Source = str | CodeType | FunctionType | MethodType | Iterable[dis.Instruction]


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


def _read_text(text: str):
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
        ops.append(Op(name, int(arg or 0), value or "", address))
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


def sections(source: Source):
    if source is None:
        raise TypeError("dis.dis() renvoie None. Utilisez dis.Bytecode(f).dis() ou passez f.")
    if isinstance(source, str):
        yield from _read_text(source)
        return
    if isinstance(source, (FunctionType, MethodType)):
        source = source.__code__
    code = source if isinstance(source, CodeType) else None
    if code is not None:
        source = dis.get_instructions(code)
    elif isinstance(source, dis.Bytecode):
        code = source.codeobj
    elif not isinstance(source, Iterable):
        raise TypeError("Entrée attendue : texte de dis, fonction, code ou instructions.")
    ops = list(_read_instructions(source, code))
    if ops:
        yield "", ops
