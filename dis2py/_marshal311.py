"""Lecture statique d'un sous-ensemble de marshal CPython 3.11."""

import struct
import sys
from dataclasses import dataclass
from io import BytesIO


def _literal_repr(value) -> str:
    # Des références répétées dans des tuples peuvent démultiplier la taille de repr.
    remaining = 1 << 20
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, Code):
            raise ValueError("Objet code imbriqué dans une constante composée.")
        remaining -= len(item) + 1 if isinstance(item, (tuple, str, bytes)) else 1
        if remaining < 0:
            raise ValueError("Constante marshal trop grande à afficher.")
        if isinstance(item, tuple):
            pending.extend(item)
    return repr(value)


@dataclass(frozen=True)
class Code:
    data: bytes
    constants: tuple
    names: tuple[str, ...]
    localsplus: tuple[str, ...]
    qualname: str
    argcount: int = 0
    kwonlycount: int = 0
    posonlycount: int = 0

    def signature(self) -> tuple[str, ...]:
        """Noms des paramètres, en ignorant les locaux ajoutés par PyArmor."""
        positional = self.localsplus[:self.posonlycount + self.argcount]
        keyword = self.localsplus[self.posonlycount + self.argcount:
                                  self.posonlycount + self.argcount + self.kwonlycount]
        return tuple(n for n in (*positional, *keyword) if not n.startswith("*"))

    def operand(self, name: str, index: int, default: str) -> str:
        try:
            if name in {"LOAD_CONST", "KW_NAMES"}:
                obj = self.constants[index]
                if isinstance(obj, Code):
                    return f"<code object {obj.qualname} at marshal>"
                return _literal_repr(obj)
            if name in {"LOAD_FAST", "STORE_FAST", "LOAD_DEREF", "STORE_DEREF", "LOAD_CLASSDEREF"}:
                return self.localsplus[index]
            if name == "LOAD_GLOBAL":
                return self.names[index >> 1]
            if name in {"LOAD_NAME", "STORE_NAME", "STORE_GLOBAL", "IMPORT_NAME",
                        "LOAD_ATTR", "STORE_ATTR", "LOAD_METHOD"}:
                return self.names[index]
        except IndexError as exc:
            raise ValueError(f"Indice hors limites pour {name} {index}.") from exc
        return default


def looks_like_code(data: bytes | bytearray) -> bool:
    # Type code, cinq entiers, puis le champ co_code de type bytes.
    return (len(data) >= 22 and data[0] & 127 == ord("c")
            and data[3:5] == data[7:9] == data[11:13] == b"\0\0"
            and data[21] & 127 == ord("s"))


class _Reader:
    def __init__(self, data):
        self.stream = BytesIO(data)
        self.refs = []

    def read(self, size):
        if size < 0:
            raise ValueError("Taille marshal négative.")
        data = self.stream.read(size)
        if len(data) != size:
            raise ValueError("Flux marshal tronqué.")
        return data

    def integer(self):
        return int.from_bytes(self.read(4), "little", signed=True)

    def item(self, depth=0):
        if depth > 64:
            raise ValueError("Imbrication marshal excessive.")
        tag = self.read(1)[0]
        kind = chr(tag & 127)
        slot = len(self.refs)
        if tag & 128:
            self.refs.append(self)  # Réserver l'indice avant de lire les enfants.
        if kind == "r":
            index = self.integer()
            if not 0 <= index < slot or self.refs[index] is self:
                raise ValueError("Référence marshal invalide ou cyclique.")
            value = self.refs[index]
        elif kind == "c":
            value = self.code(depth + 1)
        elif kind in "NF.T":
            value = {"N": None, "F": False, "T": True, ".": Ellipsis}[kind]
        elif kind == "i":
            value = self.integer()
        elif kind == "g":
            value = struct.unpack("<d", self.read(8))[0]
        elif kind in "sazAZut":
            size = self.read(1)[0] if kind in "zZ" else self.integer()
            raw = self.read(size)
            value = raw if kind == "s" else raw.decode("utf-8", "surrogatepass")
        elif kind in ")(":
            count = self.read(1)[0] if kind == ")" else self.integer()
            if count < 0:
                raise ValueError("Taille de tuple marshal négative.")
            value = tuple(self.item(depth + 1) for _ in range(count))
        else:
            raise ValueError(f"Type marshal non pris en charge à l'octet {self.stream.tell() - 1}.")
        if tag & 128:
            self.refs[slot] = value
        return value

    def code(self, depth):
        argcount, kwonlycount, posonlycount, stacksize = (self.integer() for _ in range(4))
        flags = self.integer()
        data, constants, names, localsplus, kinds, filename, name, qualname = (
            self.item(depth) for _ in range(8)
        )
        self.read(4)  # Première ligne.
        lines, exceptions = self.item(depth), self.item(depth)
        if flags & 0x20000000:
            # Cette variante ajoute un champ de longueur variable après chaque objet.
            self.read(self.read(1)[0])
        if not (all(isinstance(x, bytes) for x in (data, kinds, lines, exceptions))
                and isinstance(constants, tuple) and isinstance(names, tuple)
                and isinstance(localsplus, tuple) and len(kinds) == len(localsplus)
                and all(isinstance(x, str) for x in (filename, name, qualname, *names, *localsplus))):
            raise ValueError("Champs d'objet code marshal invalides.")
        return Code(data, constants, names, localsplus, qualname,
                    argcount, kwonlycount, posonlycount)


def read_codes(data: bytes | bytearray):
    if sys.implementation.name != "cpython" or sys.version_info[:2] != (3, 11):
        raise ValueError("La lecture des objets marshal nécessite CPython 3.11.")
    reader = _Reader(data)
    root = reader.item()
    if reader.stream.read(1):
        raise ValueError("Données supplémentaires après l'objet marshal.")
    pending = [root]
    seen = set()
    while pending:
        code = pending.pop()
        if id(code) in seen:
            continue
        seen.add(id(code))
        yield code
        pending.extend(c for c in reversed(code.constants) if isinstance(c, Code))
