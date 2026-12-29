"""Traduction d'un désassemblage CPython en pseudocode Python."""

from ._flow import Translator
from ._input import Source, sections
from ._stack import TranslationError

__all__ = ["to_pseudocode", "TranslationError"]


def to_pseudocode(source: Source, *, strict: bool = False) -> str:
    """Traduit du texte produit par dis, une fonction, du code ou des instructions.

    Les opérations non reconnues sont signalées en commentaire. Avec strict=True,
    la première difficulté de traduction lève TranslationError.
    """
    results = []
    for title, ops in sections(source):
        body = Translator(ops, strict).render()
        results.append(f"# {title}\n{body}" if title else body)
    if not results:
        raise ValueError("Le désassemblage ne contient aucune instruction.")
    return "\n\n".join(results)
