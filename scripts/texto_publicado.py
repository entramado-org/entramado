#!/usr/bin/env python3
"""Texto que el sitio muestra, un campo por línea, tal como queda tras cargar el YAML (spec 077).

El escáner de PII lee ficheros línea a línea; un titular que el YAML reparte entre dos líneas se muestra en
la web como una sola. `publicar.sh` escanea esta salida además del árbol, para que la regla se aplique al
texto que de verdad se publica.

    python3 scripts/texto_publicado.py [--origenes origenes.txt] datos/feed.yaml datos/documentos.yaml > texto.txt
"""
import os
import sys

import yaml


def campos(valor, donde=""):
    """(texto, de dónde sale) de cada campo: `items › 12 › titulo`, contando desde 1."""
    if isinstance(valor, dict):
        for k, v in valor.items():
            yield from campos(v, f"{donde} › {k}" if donde else str(k))
    elif isinstance(valor, list):
        for n, v in enumerate(valor, 1):
            yield from campos(v, f"{donde} › {n}")
    elif valor is not None:
        yield " ".join(str(valor).split()), donde


def main(args):
    # --origenes RUTA: en la línea N de RUTA, el fichero y el campo de los que sale la línea N de la salida.
    origenes = None
    if args[:1] == ["--origenes"]:
        # El mapa no puede ser una de las entradas: abrirlo para escribir la vaciaría.
        if any(os.path.exists(args[1]) and os.path.exists(r) and os.path.samefile(args[1], r) for r in args[2:]):
            print("--origenes no puede ser un fichero de entrada", file=sys.stderr)
            return 1
        origenes, args = open(args[1], "w", encoding="utf-8"), args[2:]
    n = 0
    for ruta in args:
        with open(ruta, encoding="utf-8") as f:
            for campo, donde in campos(yaml.safe_load(f)):
                n += 1
                print(campo)
                if origenes:
                    print(f"{ruta}: {donde}", file=origenes)
    if origenes:
        origenes.close()
    # Sin ningún campo, el escáner no habría leído nada de lo que se publica.
    return 0 if n else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
