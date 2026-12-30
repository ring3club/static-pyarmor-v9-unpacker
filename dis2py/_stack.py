"""Simulation symbolique de la pile. Aucune instruction de l'entrée n'est exécutée."""

import ast
import re

from ._input import Op


class TranslationError(ValueError):
    """Instruction ou structure impossible à restituer fidèlement."""


_BINARY = {
    "+": ast.Add, "-": ast.Sub, "*": ast.Mult, "/": ast.Div, "//": ast.FloorDiv,
    "**": ast.Pow, "%": ast.Mod, "@": ast.MatMult, "&": ast.BitAnd, "|": ast.BitOr,
    "^": ast.BitXor, "<<": ast.LShift, ">>": ast.RShift,
}
_OLD_BINARY = {
    "ADD": "+", "SUBTRACT": "-", "MULTIPLY": "*", "TRUE_DIVIDE": "/",
    "FLOOR_DIVIDE": "//", "POWER": "**", "MODULO": "%", "MATRIX_MULTIPLY": "@",
    "AND": "&", "OR": "|", "XOR": "^", "LSHIFT": "<<", "RSHIFT": ">>",
}
_COMPARE = {
    "==": ast.Eq, "!=": ast.NotEq, ">": ast.Gt, ">=": ast.GtE,
    "<": ast.Lt, "<=": ast.LtE, "is": ast.Is, "is not": ast.IsNot,
    "in": ast.In, "not in": ast.NotIn,
}
_UNARY = {
    "UNARY_NEGATIVE": ast.USub, "UNARY_POSITIVE": ast.UAdd,
    "UNARY_INVERT": ast.Invert, "UNARY_NOT": ast.Not,
}
_IGNORE = {
    "CACHE", "RESUME", "EXTENDED_ARG", "NOP", "PUSH_NULL", "PRECALL",
    "COPY_FREE_VARS", "MAKE_CELL", "GET_ITER", "END_FOR", "POP_ITER", "TO_BOOL",
}
STORES = {"STORE_FAST", "STORE_NAME", "STORE_GLOBAL", "STORE_DEREF"}


def identifier(value: str) -> str:
    value = value.removeprefix("NULL + ").removesuffix(" + NULL").removesuffix(" + NULL|self")
    if not value.isidentifier():
        raise TranslationError(f"identifiant absent ou invalide ({value})")
    return value


def _literal(value: str) -> ast.expr:
    try:
        node = ast.parse(value, mode="eval").body
        ast.literal_eval(node)  # Vérifie que le texte représente bien une constante.
        return node
    except (SyntaxError, ValueError, TypeError) as exc:
        raise TranslationError(f"constante non reconnue ({value})") from exc


def _string_part(node: ast.expr) -> ast.expr:
    # Une constante symbolique co_consts[i] doit être interpolée dans la f-string.
    if isinstance(node, ast.Subscript):
        return ast.FormattedValue(node, -1, None)
    return node


def _keys(node: ast.expr, count: int) -> list[str]:
    if isinstance(node, ast.Tuple) and len(node.elts) <= count:
        if all(isinstance(k, ast.Constant) and isinstance(k.value, str) for k in node.elts):
            return [k.value for k in node.elts]
    raise TranslationError("noms des arguments invalides")


class Stack(list[ast.expr]):
    keywords: ast.expr | None = None
    missing_keywords: int | None = None

    def take(self, n: int) -> list[ast.expr]:
        if n > len(self):
            raise TranslationError("missing stack")
        start = len(self) - n
        result = self[start:]
        del self[start:]
        return result

    def one(self) -> ast.expr:
        return self.take(1)[0]

    def step(self, op: Op) -> str | None:
        """Empile une expression ou renvoie une instruction complète."""
        name, n, value = op.name, op.arg, op.value
        if name in _IGNORE:
            return None
        if name in {"LOAD_CONST", "RETURN_CONST", "LOAD_SMALL_INT"}:
            if name == "LOAD_CONST" and n == 3 and value[:2] in {"b'", 'b"'}:
                return None  # Blobs chiffrés PyArmor : sans intérêt pour la restitution.
            if name == "LOAD_SMALL_INT":
                value = str(n)
            if not value:
                expr = ast.Subscript(ast.Name("co_consts"), ast.Constant(n))
            elif code := re.match(r"<code object (\S+) at ", value):
                expr = ast.Call(ast.Name("code"), [ast.Constant(code[1])], [])
            else:
                expr = _literal(value)
            if name == "RETURN_CONST":
                return f"return {ast.unparse(expr)}"
            self.append(expr)
        elif name in {"LOAD_FAST", "LOAD_NAME", "LOAD_GLOBAL", "LOAD_DEREF",
                      "LOAD_FAST_CHECK", "LOAD_FAST_BORROW", "LOAD_CLASSDEREF"}:
            self.append(ast.Name(identifier(value)))
        elif name in {"LOAD_FAST_LOAD_FAST", "LOAD_FAST_BORROW_LOAD_FAST_BORROW"}:
            self.extend(ast.Name(identifier(v.strip())) for v in value.split(","))
        elif name in {"LOAD_ATTR", "LOAD_METHOD"}:
            self.append(ast.Attribute(self.one(), identifier(value)))
        elif name == "BINARY_SUBSCR" or (name == "BINARY_OP" and value == "[]"):
            obj, key = self.take(2)
            self.append(ast.Subscript(obj, key))
        elif name == "BUILD_SLICE" and n in (2, 3):
            self.append(ast.Slice(*(None if isinstance(x, ast.Constant) and x.value is None else x
                                    for x in self.take(n))))
        elif name in _UNARY:
            self.append(ast.UnaryOp(_UNARY[name](), self.one()))
        elif name.startswith(("BINARY_", "INPLACE_")):
            symbol = value.removesuffix("=") if name == "BINARY_OP" else _OLD_BINARY.get(name.split("_", 1)[1])
            if symbol not in _BINARY:
                raise TranslationError(f"opérateur inconnu ({value})")
            left, right = self.take(2)
            self.append(ast.BinOp(left, _BINARY[symbol](), right))
        elif name in {"COMPARE_OP", "IS_OP", "CONTAINS_OP"}:
            if name == "IS_OP":
                value = "is not" if n else "is"
            elif name == "CONTAINS_OP":
                value = "not in" if n else "in"
            value = value.removeprefix("bool(").removesuffix(")")
            if value not in _COMPARE:
                raise TranslationError(f"comparaison inconnue ({value})")
            left, right = self.take(2)
            self.append(ast.Compare(left, [_COMPARE[value]()], [right]))
        elif name in {"BUILD_LIST", "BUILD_SET", "BUILD_TUPLE"}:
            kind = {"BUILD_LIST": ast.List, "BUILD_SET": ast.Set, "BUILD_TUPLE": ast.Tuple}[name]
            self.append(kind(self.take(n)))
        elif name == "LIST_EXTEND" and n == 1:
            target, items = self.take(2)
            if not isinstance(target, ast.List):
                raise TranslationError("liste attendue")
            target.elts.extend(items.elts if isinstance(items, ast.Tuple) else [ast.Starred(items)])
            self.append(target)
        elif name == "BUILD_MAP":
            pairs = self.take(n * 2)
            self.append(ast.Dict(pairs[::2], pairs[1::2]))
        elif name == "BUILD_CONST_KEY_MAP":
            keys = self.one()
            if not isinstance(keys, ast.Tuple) or len(keys.elts) != n:
                raise TranslationError("clés du dictionnaire manquantes")
            self.append(ast.Dict(keys.elts, self.take(n)))
        elif name == "KW_NAMES":
            if not value:
                self.missing_keywords = n
                raise TranslationError(f"noms absents du texte (co_consts[{n}])")
            self.keywords = _literal(value)
        elif name == "CALL_FUNCTION_EX" and n in (0, 1):
            kwargs = [ast.keyword(None, self.one())] if n else []
            args = self.one()
            target = self.one()
            positional = args.elts if isinstance(args, ast.Tuple) else [ast.Starred(args)]
            if isinstance(target, ast.Constant):
                # Certains fichiers contiennent une référence symbolique à l'appelable.
                positional = [target, *positional]
                target = ast.Name("call_constant")
            self.append(ast.Call(target, positional, kwargs))
        elif name in {"CALL", "CALL_FUNCTION", "CALL_METHOD", "CALL_FUNCTION_KW", "CALL_KW"}:
            names = self.one() if name.endswith("_KW") else self.keywords
            self.keywords = None
            keys = _keys(names, n) if names is not None else []
            args = self.take(n)
            if self.missing_keywords is not None:
                ref = ast.Subscript(ast.Name("co_consts"), ast.Constant(self.missing_keywords))
                self.missing_keywords = None
                self.append(ast.Call(ast.Name("call_with_kw_names"), [self.one(), ast.Tuple(args), ref], []))
                return None
            split = n - len(keys)
            kwargs = [ast.keyword(k, v) for k, v in zip(keys, args[split:])]
            self.append(ast.Call(self.one(), args[:split], kwargs))
        elif name == "MAKE_FUNCTION" and n == 0:
            self.append(ast.Call(ast.Name("function"), [self.one()], []))
        elif name == "FORMAT_VALUE":
            spec = _string_part(self.one()) if n & 4 else None
            formatted = ast.FormattedValue(self.one(), (-1, 115, 114, 97)[n & 3], spec)
            self.append(ast.JoinedStr([formatted]))
        elif name == "BUILD_STRING":
            parts = self.take(n)
            self.append(ast.JoinedStr([v for p in parts for v in
                                       (p.values if isinstance(p, ast.JoinedStr) else [_string_part(p)])]))
        elif name in STORES:
            return f"{identifier(value)} = {ast.unparse(self.one())}"
        elif name == "STORE_ATTR":
            rhs, obj = self.take(2)
            return f"{ast.unparse(ast.Attribute(obj, identifier(value)))} = {ast.unparse(rhs)}"
        elif name == "STORE_SUBSCR":
            rhs, obj, key = self.take(3)
            return f"{ast.unparse(ast.Subscript(obj, key))} = {ast.unparse(rhs)}"
        elif name == "POP_TOP":
            return ast.unparse(self.one())
        elif name == "RETURN_VALUE":
            return f"return {ast.unparse(self.one())}"
        elif name == "RAISE_VARARGS" and n <= 2:
            return ("raise " + " from ".join(map(ast.unparse, self.take(n)))).rstrip()
        else:
            raise TranslationError("opcode non pris en charge")
        return None
