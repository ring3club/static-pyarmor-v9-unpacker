"""Traduction d'un désassemblage CPython en pseudocode Python."""

import re

from ._flow import Translator
from ._input import Source, sections
from ._stack import TranslationError

__all__ = ["to_pseudocode", "TranslationError"]


def _function_name(title: str) -> str:
    """Extrait un nom de fonction valide d'un titre tel que '<code object f at 0x...>'."""
    match = re.match(r"<code object (\S+) at ", title)
    if match:
        title = match.group(1)
    name = title.replace("<locals>", "").replace(".", "_")
    name = re.sub(r"\W", "_", name).strip("_")
    return name or "fonction"


def to_pseudocode(source: Source, *, strict: bool = False) -> str:
    """Traduit du texte produit par dis, du bytecode brut, une fonction, du code ou des instructions.

    Les bytes et bytearray peuvent contenir du bytecode brut (noms et constantes
    symboliques) ou un objet code sérialisé au format marshal de CPython 3.11.
    Les opérations non reconnues sont signalées en commentaire. Avec strict=True,
    la première difficulté de traduction lève TranslationError.
    """
    results, module = [], []
    for title, ops, signature in sections(source):
        body = Translator(ops, strict).render()
        if not title:
            results.append(body)
        elif title == "<module>":
            # Un module ne rend rien : la valeur implicite est du bruit.
            lines = body.splitlines()
            while lines and lines[-1].strip() in {"return None", "pass"}:
                lines.pop()
            module.append("# <module>\n" + "\n".join(lines))
        else:
            params = ", ".join(signature)
            header = f"def {_function_name(title)}({params}):"
            body = "\n".join(f"    {line}" for line in body.splitlines()) or "    pass"
            results.append(f"{header}\n{body}")
    # Les définitions précèdent le code de niveau module pour rester exécutables.
    results = [*results, *module]
    if not results:
        raise ValueError("Le désassemblage ne contient aucune instruction.")
    return "\n\n".join(results)
