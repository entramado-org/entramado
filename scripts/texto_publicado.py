#!/usr/bin/env python3
"""Texto que el sitio muestra, un campo por línea, tal como queda tras cargar el YAML (spec 077).

El escáner de PII lee ficheros línea a línea; un titular que el YAML reparte entre dos líneas se muestra en
la web como una sola. `publicar.sh` escanea esta salida además del árbol, para que la regla se aplique al
texto que de verdad se publica.

    python3 scripts/texto_publicado.py [--origenes origenes.txt] datos/feed.yaml datos/documentos.yaml > texto.txt
"""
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
        origenes, args = open(args[1], "w", encoding="utf-8"), args[2:]
    for ruta in args:
        with open(ruta, encoding="utf-8") as f:
            for campo, donde in campos(yaml.safe_load(f)):
                print(campo)
                if origenes:
                    print(f"{ruta}: {donde}", file=origenes)
    if origenes:
        origenes.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
