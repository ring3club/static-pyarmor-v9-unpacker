# dis2py

`to_pseudocode(source, *, strict=False)` renvoie une chaîne de pseudocode Python
à partir d'un désassemblage CPython. La bibliothèque n'exécute pas la fonction
analysée et n'a aucune dépendance à l'exécution.

Depuis la racine du dépôt, installez-la avec `python -m pip install ./dis2py`.
Vous pouvez aussi l'importer directement depuis cette racine.

## Utilisation

`dis.dis(f)` écrit du texte et renvoie `None`. Pour récupérer ce texte dans
une chaîne, utilisez `dis.Bytecode(f).dis()`.

```python
import dis
from dis2py import to_pseudocode

def somme_positive(valeurs):
    total = 0
    for x in valeurs:
        if x > 0:
            total += x
    return total

texte = dis.Bytecode(somme_positive).dis()
print(to_pseudocode(texte))
```

Résultat sous CPython 3.11

```python
total = 0
for x in valeurs:
    if x > 0:
        total = total + x
return total
```

Pour capturer la sortie exacte de `dis.dis`, y compris les fonctions imbriquées,
utilisez son argument `file`. Chaque désassemblage sera traduit séparément.

```python
from io import StringIO

sortie = StringIO()
dis.dis(somme_positive, file=sortie)
print(to_pseudocode(sortie.getvalue()))
```

La fonction accepte également un objet fonction ou méthode, un objet code,
un `dis.Bytecode` ou un itérable de `dis.Instruction`.

```python
print(to_pseudocode(somme_positive))
print(to_pseudocode(dis.get_instructions(somme_positive)))
```

## Bytecode brut

Comme `dis.dis`, `to_pseudocode` accepte directement des `bytes` ou un
`bytearray` contenant du bytecode CPython de la version de Python utilisée.

```python
def incrementer(x):
    return x + 1

print(to_pseudocode(incrementer.__code__.co_code))
# Sous CPython 3.11 : return local_0 + co_consts[1]
```

Le bytecode brut ne contient pas les tables des noms et des constantes.
Les repères `local_0`, `name_0`, `deref_0` et `co_consts[1]` indiquent les
indices correspondants. Pour obtenir `return x + 1`, passez directement
`incrementer` ou `incrementer.__code__`.

## Objets code sérialisés

Sous CPython 3.11, la bibliothèque reconnaît aussi les octets d'un objet
code `marshal` sans en-tête `.pyc`. Elle lit les noms, les constantes et les
fonctions imbriquées sans charger le module ni exécuter son contenu.

```python
from pathlib import Path
from dis2py import to_pseudocode

print(to_pseudocode(Path("decrypted_demo_bodies.bin").read_bytes()))
```

Le lecteur couvre un sous-ensemble du format 3.11 et la variante avec un
champ supplémentaire en fin d'objet observée dans cette démo. Les types
non gérés et les données tronquées provoquent une `ValueError`. Les appels
dont la cible est une constante sont représentés par `call_constant(...)`.
Les gestionnaires d'exception finaux non traduits sont signalés en commentaire.

## Fidélité et limites

- Version testée avec CPython 3.11.9. Le format et les opcodes varient entre
  les versions. Les étiquettes de type `L1` sont aussi reconnues.
- Les expressions, affectations, appels, collections, conditions, boucles
  simples et retours sont reconstruits à partir de la pile et des sauts.
  La signature et les commentaires du code source ne sont pas restitués.
  Un `return None` implicite peut apparaître.
- En Python 3.11, le texte de `KW_NAMES` ne contient souvent qu'un index.
  Dans ce cas, `call_with_kw_names` indique l'appel incomplet. Passez la
  fonction, son code ou un `dis.Bytecode` pour retrouver les noms.
- Les compréhensions, les générateurs, `try/except`, les blocs asynchrones et
  les sauts complexes peuvent produire une traduction partielle ou incorrecte.
  Gardez le résultat comme aide à la lecture.
- Une instruction non reconnue produit un commentaire et la traduction
  continue si possible. Avec `strict=True`, la première difficulté détectée
  lève `dis2py.TranslationError`. Une entrée vide ou mal formée lève
  `ValueError`, un type incompatible lève `TypeError`.

## Tests

Depuis la racine du dépôt, lancez `python -m unittest discover -s dis2py/tests -v`.
