"""Reconstruction des blocs à partir des cibles des sauts."""

import ast

from ._input import Op
from ._stack import STORES, Stack, TranslationError, identifier


def _indent(lines: list[str]) -> list[str]:
    if all(line.startswith("#") for line in lines):
        lines = [*lines, "pass"]
    return ["    " + line for line in lines]


def _condition(name: str, expr: ast.expr) -> ast.expr:
    # La branche qui suit immédiatement le saut est celle où il n'est pas pris.
    if name.endswith("_IF_TRUE"):
        return ast.UnaryOp(ast.Not(), expr)
    if name.endswith("_IF_FALSE"):
        return expr
    if name.endswith(("_IF_NONE", "_IF_NOT_NONE")):
        test = ast.Is() if name.endswith("_IF_NOT_NONE") else ast.IsNot()
        return ast.Compare(expr, [test], [ast.Constant(None)])
    raise TranslationError("condition inconnue")


class Translator:
    def __init__(self, ops: list[Op], strict: bool):
        self.ops = ops
        self.strict = strict
        self.addresses = {op.address: i for i, op in enumerate(ops) if op.address}
        self.loops: list[tuple[int, int]] = []

    def target(self, op: Op) -> int:
        address = op.value.removeprefix("to ")
        if address not in self.addresses:
            raise TranslationError(f"cible de saut introuvable ({op.value})")
        return self.addresses[address]

    def render(self) -> str:
        lines, stack = self.block(0, len(self.ops))
        lines.extend(map(ast.unparse, stack))
        return "\n".join(lines)

    def statements(self, start: int, end: int) -> list[str]:
        lines, stack = self.block(start, end)
        if stack:
            raise TranslationError("pile non vide à la fin du bloc")
        return _indent(lines)

    def loop_body(self, start: int, end: int, header: int, exit_index: int) -> list[str]:
        self.loops.append((header, exit_index))
        try:
            return self.statements(start, end)
        finally:
            self.loops.pop()

    def assignment(self, i: int, end: int) -> tuple[str, int]:
        unpack = self.ops[i].name == "UNPACK_SEQUENCE"
        count = self.ops[i].arg if unpack else 1
        i += int(unpack)
        if not count or i + count > end or any(op.name not in STORES for op in self.ops[i:i + count]):
            raise TranslationError("cible d'affectation complexe")
        names = ", ".join(identifier(op.value) for op in self.ops[i:i + count])
        return names + ("," if unpack and count == 1 else ""), i + count

    def block(self, start: int, end: int) -> tuple[list[str], Stack]:
        lines = []
        stack = Stack()
        i = start
        while i < end:
            op = self.ops[i]
            try:
                if (op.name == "PUSH_EXC_INFO" and i > start and end == len(self.ops)
                        and self.ops[i - 1].name == "RETURN_VALUE"
                        and self.ops[-1].name == "RERAISE"):
                    if self.strict:
                        raise TranslationError("gestionnaire d'exception non pris en charge")
                    lines.append("# Gestionnaire d'exception final non traduit.")
                    break
                if (op.name == "LOAD_CONST" and op.value.startswith("<code object ")
                        and i + 2 < end and self.ops[i + 1].name == "MAKE_FUNCTION"
                        and self.ops[i + 2].name in STORES):
                    # Le corps est restitué séparément sous forme de def.
                    i += 3
                    continue
                if (op.name == "IMPORT_NAME" and i + 1 < end
                        and self.ops[i + 1].name in STORES
                        and self.ops[i + 1].value == op.value and op.value.isidentifier()
                        and len(stack) >= 2 and isinstance(stack[-2], ast.Constant)
                        and stack[-2].value == 0 and isinstance(stack[-1], ast.Constant)
                        and stack[-1].value is None):
                    stack.take(2)
                    lines.append(f"import {op.value}")
                    i += 2
                    continue
                if op.name == "GET_ITER" and (i + 1 == end or self.ops[i + 1].name not in {"FOR_ITER", "EXTENDED_ARG"}):
                    raise TranslationError("itérateur hors boucle for simple")
                if op.name == "UNPACK_SEQUENCE":
                    names, after = self.assignment(i, end)
                    lines.append(f"{names} = {ast.unparse(stack.one())}")
                    i = after
                    continue
                if op.name == "FOR_ITER" or "JUMP" in op.name:
                    i = self.branch(i, end, lines, stack)
                    continue
                line = stack.step(op)
                if line:
                    lines.append(line)
            except TranslationError as exc:
                message = f"{op.name} {op.arg} ({op.value}) : {exc}"
                if self.strict:
                    raise TranslationError(message) from exc
                lines.append(f"# {message}")
                # Sans les noms, conserver les valeurs de l'appel dans leur ordre.
                if op.name != "KW_NAMES":
                    stack = Stack()
            i += 1
        return lines, stack

    def branch(self, i: int, end: int, lines: list[str], stack: Stack) -> int:
        op = self.ops[i]
        stop = self.target(op)
        if not i < stop <= end:
            raise TranslationError("saut hors du bloc courant")
        tail = self.ops[stop - 1]

        if op.name == "JUMP_FORWARD":
            return stop

        if op.name == "FOR_ITER":
            if (i + 2 >= stop
                    or tail.name not in {"JUMP_BACKWARD", "JUMP_ABSOLUTE"}
                    or self.target(tail) != i):
                raise TranslationError("boucle for complexe")
            var, start = self.assignment(i + 1, stop - 1)
            body = self.loop_body(start, stop - 1, i, stop)
            lines.append(f"for {var} in {ast.unparse(stack.one())}:")
            lines.extend(body)
            return stop

        if op.name in {"JUMP_IF_FALSE_OR_POP", "JUMP_IF_TRUE_OR_POP"}:
            body, result = self.block(i + 1, stop)
            if body or len(result) != 1:
                raise TranslationError("expression booléenne complexe")
            operator = ast.And() if "FALSE" in op.name else ast.Or()
            stack.append(ast.BoolOp(operator, [stack.one(), result.one()]))
            return stop

        if not op.name.startswith("POP_JUMP"):
            raise TranslationError("saut non structuré")
        expr = stack.one()
        if (op.name.endswith("_IF_TRUE") and tail.name.startswith("POP_JUMP")
                and tail.name.endswith("_IF_FALSE") and stop < self.target(tail) <= end):
            # Dans "if a or b", le premier saut vise directement le corps.
            body, result = self.block(i + 1, stop - 1)
            if body or len(result) != 1:
                raise TranslationError("condition complexe")
            test = ast.BoolOp(ast.Or(), [expr, result.one()])
            i, stop = stop - 1, self.target(tail)
            tail = self.ops[stop - 1]
        else:
            test = _condition(op.name, expr)
        condition = ast.unparse(test)

        if self.loops and tail.name in {"JUMP_FORWARD", "JUMP_BACKWARD", "JUMP_ABSOLUTE"}:
            header, exit_index = self.loops[-1]
            target = self.target(tail)
            if target in (header, exit_index):
                last = stop - 1
                if last > i + 1 and self.ops[last - 1].name == "POP_TOP" and self.ops[header].name == "FOR_ITER":
                    last -= 1  # Retrait de l'itérateur avant break.
                body, pending = self.block(i + 1, last)
                if pending:
                    raise TranslationError("saut avec pile non vide")
                body.append("break" if target == exit_index else "continue")
                lines.extend([f"if {condition}:", *_indent(body)])
                return stop

        # CPython 3.11 peut dupliquer le retour implicite à la fin du while.
        back = stop - 1
        if (tail.name == "RETURN_VALUE" and back >= i + 3 and stop + 1 < end
                and self.ops[stop + 1].name == "RETURN_VALUE"
                and self.ops[stop - 2].name == self.ops[stop].name == "LOAD_CONST"
                and self.ops[stop - 2].value == self.ops[stop].value == "None"):
            back -= 2

        # Le test du while est répété juste avant le saut arrière.
        if self.ops[back].name.startswith("POP_JUMP") and self.target(self.ops[back]) == i + 1:
            first = back - 1
            previous = i - 1
            while first > i and previous >= 0:
                a, b = self.ops[first], self.ops[previous]
                if (a.name, a.arg, a.value) != (b.name, b.arg, b.value):
                    break
                first -= 1
                previous -= 1
            if first == back - 1:
                raise TranslationError("test de boucle non reconnu")
            body = self.loop_body(i + 1, first + 1, previous + 1, stop)
            lines.append(f"while {condition}:")
            lines.extend(body)
            return stop
        if tail.name in {"JUMP_ABSOLUTE", "JUMP_BACKWARD"} and self.target(tail) <= i:
            body = self.loop_body(i + 1, stop - 1, self.target(tail), stop)
            lines.append(f"while {condition}:")
            lines.extend(body)
            return stop

        # Un saut au-delà de la branche fausse délimite un else ou un ternaire.
        if tail.name == "JUMP_FORWARD":
            join = self.target(tail)
            if not stop < join <= end:
                raise TranslationError("fin de condition hors du bloc")
            yes, left = self.block(i + 1, stop - 1)
            no, right = self.block(stop, join)
            if not yes and not no and len(left) == len(right) == 1:
                stack.append(ast.IfExp(test, left.one(), right.one()))
            elif not left and not right:
                lines.extend([f"if {condition}:", *_indent(yes), "else:", *_indent(no)])
            else:
                raise TranslationError("branches incompatibles")
            return join

        body = self.statements(i + 1, stop)
        lines.extend([f"if {condition}:", *body])
        return stop
