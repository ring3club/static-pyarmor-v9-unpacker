import dis
import io
import marshal
import sys
import unittest

from dis2py import TranslationError, to_pseudocode


def capture(fn, **options):
    buffer = io.StringIO()
    dis.dis(fn, file=buffer, **options)
    return buffer.getvalue()


class TranslationTests(unittest.TestCase):
    def check_translation(self, fn, expected):
        for source in (fn, fn.__code__, capture(fn), dis.Bytecode(fn).dis(),
                       dis.Bytecode(fn), dis.get_instructions(fn)):
            with self.subTest(source=type(source).__name__):
                self.assertEqual(to_pseudocode(source, strict=True), expected)

    def test_precedence_and_no_execution(self):
        def example(a, b):
            x = (a + b) * 2
            return nonexistent(x - (a - b))

        self.check_translation(example, "x = (a + b) * 2\nreturn nonexistent(x - (a - b))")

    def test_methods_subscripts_and_strings(self):
        def example(obj, i):
            obj.name = obj.items[i].strip()
            obj.items[i] = "a ) ( b"
            return obj.items[1:-1]

        self.check_translation(example, "obj.name = obj.items[i].strip()\n"
                               "obj.items[i] = 'a ) ( b'\nreturn obj.items[1:-1]")

    def test_collections(self):
        def example(pair):
            x, y = pair
            return {"data": [x, y], "ids": [1, 2, 3], "value": f"v={x!r}"}

        self.check_translation(example, "x, y = pair\nreturn "
                               "{'data': [x, y], 'ids': [1, 2, 3], 'value': f'v={x!r}'}")

    def test_condition(self):
        def example(x):
            if x is None:
                return 0
            if x < 0:
                y = -x
            else:
                y = x
            return y

        self.check_translation(example, "if x is None:\n    return 0\nif x < 0:\n"
                               "    y = -x\nelse:\n    y = x\nreturn y")

    def test_ternary_and_boolean(self):
        def example(a, b):
            x = a or b
            return x if x > 0 else -1

        self.check_translation(example, "x = a or b\nreturn x if x > 0 else -1")

    def test_short_circuit_condition(self):
        def example(a, b):
            if a or b:
                return 1
            return 0

        self.check_translation(example, "if a or b:\n    return 1\nreturn 0")

    def test_nested_blocks(self):
        def example(xs):
            total = 0
            for key, x in xs:
                if key == 0:
                    continue
                if x < 0:
                    break
                if x > 2:
                    total += x
            return total

        self.check_translation(example, "total = 0\nfor key, x in xs:\n"
                               "    if key == 0:\n        continue\n"
                               "    if x < 0:\n        break\n"
                               "    if x > 2:\n        total = total + x\nreturn total")

    def test_while(self):
        def example(n):
            while n > 0:
                if n == 3:
                    break
                n -= 1
            return n

        self.check_translation(example, "while n > 0:\n    if n == 3:\n"
                               "        break\n    n = n - 1\nreturn n")

    def test_keyword_metadata(self):
        def example(values):
            return sorted(values, reverse=True)

        for source in (example, dis.Bytecode(example)):
            self.assertEqual(to_pseudocode(source, strict=True), "return sorted(values, reverse=True)")
        text = capture(example)
        if "KW_NAMES" in text:
            self.assertIn("call_with_kw_names(sorted, (values, True), co_consts[", to_pseudocode(text))
            with self.assertRaisesRegex(TranslationError, "KW_NAMES"):
                to_pseudocode(text, strict=True)

    def test_while_at_end_of_function(self):
        def example(n):
            while n > 0:
                n -= 1

        self.check_translation(example, "while n > 0:\n    n = n - 1\nreturn None")

    def test_unsupported_iterator_is_not_translated_as_a_call(self):
        text = "0 LOAD_FAST 0 (xs)\n2 GET_ITER\n4 PRECALL 0\n8 CALL 0\n18 RETURN_VALUE"
        self.assertIn("# GET_ITER", to_pseudocode(text))
        self.assertNotIn("xs()", to_pseudocode(text))

    def test_nested_disassembly(self):
        text = capture("def double(x): return x * 2\nprint(double(4))")
        result = to_pseudocode(text)
        self.assertIn("print(double(4))", result)
        self.assertIn("def double():", result)
        self.assertIn("    return x * 2", result)

    def test_caches(self):
        def example(x):
            return len(x) + 1

        text = capture(example, show_caches=True)
        self.assertEqual(to_pseudocode(text, strict=True), "return len(x) + 1")

    def test_raw_bytecode(self):
        def example(x):
            y = x + 1
            if y:
                return len(y)
            return x

        raw = example.__code__.co_code
        expected = ("local_1 = local_0 + co_consts[1]\nif local_1:\n"
                    "    return name_0(local_1)\nreturn local_0")
        for source in (raw, bytearray(raw), capture(raw)):
            with self.subTest(source=type(source).__name__):
                self.assertEqual(to_pseudocode(source, strict=True), expected)

    def test_raw_bytecode_constant(self):
        raw = bytes([dis.opmap["LOAD_CONST"], 42, dis.opmap["RETURN_VALUE"], 0])
        self.assertEqual(to_pseudocode(raw, strict=True), "return co_consts[42]")

    def test_raw_bytecode_fstring(self):
        def example(x):
            return f"v={x:02}"

        self.assertEqual(to_pseudocode(example.__code__.co_code, strict=True),
                         "return f'{co_consts[1]}{local_0:{co_consts[2]}}'")

    def test_invalid_bytecode(self):
        for raw in (b"", bytearray(), bytes([dis.opmap["LOAD_CONST"]])):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                to_pseudocode(raw)

    def test_forward_jump_and_call_ex_preserve_return(self):
        text = """
          0 LOAD_FAST 0 (x)
          2 JUMP_FORWARD 1 (to 6)
          4 RETURN_VALUE
          6 LOAD_GLOBAL 1 (f)
          8 LOAD_FAST 1 (args)
         10 CALL_FUNCTION_EX 0
         12 POP_TOP
         14 RETURN_VALUE
        """
        self.assertEqual(to_pseudocode(text, strict=True), "f(*args)\nreturn x")
        text += "16 PUSH_EXC_INFO\n18 RERAISE 0"
        self.assertIn("return x\n# Gestionnaire", to_pseudocode(text))
        with self.assertRaisesRegex(TranslationError, "PUSH_EXC_INFO"):
            to_pseudocode(text, strict=True)

    def test_logical_labels(self):
        text = """
          2            RESUME 0
          3            LOAD_FAST_BORROW 0 (x)
                       POP_JUMP_IF_FALSE 2 (to L1)
          4            RETURN_CONST 1 (1)
          5    L1:     RETURN_CONST 2 (0)
        """
        self.assertEqual(to_pseudocode(text, strict=True), "if x:\n    return 1\nreturn 0")

    def test_unsupported(self):
        text = "0 UNKNOWN_OP 0\n2 LOAD_CONST 1 (42)\n4 RETURN_VALUE"
        result = to_pseudocode(text)
        self.assertIn("# UNKNOWN_OP", result)
        self.assertTrue(result.endswith("return 42"))
        with self.assertRaisesRegex(TranslationError, "UNKNOWN_OP"):
            to_pseudocode(text, strict=True)

    def test_invalid_inputs(self):
        with self.assertRaisesRegex(TypeError, "None"):
            to_pseudocode(None)
        for value in ("", "return 42", "0 LOAD_CONST", []):
            with self.assertRaises(ValueError):
                to_pseudocode(value)
        for text in ("0 RETURN_VALUE", "0 LOAD_CONST 0 (func())", "0 JUMP_FORWARD 3 (to 8)"):
            with self.assertRaises(TranslationError):
                to_pseudocode(text, strict=True)


@unittest.skipUnless(sys.version_info[:2] == (3, 11), "Format marshal CPython 3.11")
class MarshalTests(unittest.TestCase):
    def test_module_and_nested_functions(self):
        code = compile(
            "import time\n"
            "def calculate(left, right): return left + right * 2\n"
            "def main():\n"
            "    for i in range(3): print(calculate(i, 7))\n"
            "main()\n", "<test>", "exec")
        for data in (marshal.dumps(code), bytearray(marshal.dumps(code))):
            result = to_pseudocode(data, strict=True)
            self.assertIn("# <module>\nimport time", result)
            self.assertIn("def calculate(left, right):\n    return left + right * 2", result)
            self.assertIn("def main():\n    for i in range(3):\n"
                          "        print(calculate(i, 7))\n    return None", result)

    def test_extended_record(self):
        data = bytearray(marshal.dumps(compile("value = 42", "<test>", "exec")))
        data[20] |= 0x20
        data.extend(b"\x03abc")
        self.assertIn("value = 42", to_pseudocode(data, strict=True))
        with self.assertRaisesRegex(ValueError, "tronqué"):
            to_pseudocode(data[:-1])

    def test_invalid_records(self):
        data = marshal.dumps(compile("value = 42", "<test>", "exec"))
        for bad in (data[:-1], data + b"x", data[:22] + b"\xff" * 4):
            with self.assertRaises(ValueError):
                to_pseudocode(bad)
