#!/usr/bin/env python3
"""Texto que el lector ve en cada página construida, un bloque por línea (spec 077).

El escáner de PII lee ficheros línea a línea y el HTML reparte una frase entre etiquetas
(`Calle <strong>Olivo</strong> 10`). `publicar.sh` escanea esta salida además de los ficheros, para que la
regla se aplique al texto tal como se lee: las etiquetas en línea se unen sin separación y las de bloque
(lista cerrada `BLOQUE`) abren un bloque nuevo, uno por línea, que el escáner lee por separado (`--by-line`). También salen los atributos que llegan al lector o a un buscador (content, alt, title…).

    python3 scripts/texto_html.py web/out/index.html … > texto.txt
"""
import os
import sys
from html.parser import HTMLParser

# Solo estas etiquetas separan texto para el lector; cualquier otra (strong, ins, una etiqueta propia…) va en línea.
# `<br>` no está: es un salto dentro del mismo bloque. Si el navegador lo dibuja o no depende de CSS que aquí no se
# evalúa, así que el bloque sale de todas las maneras en que puede leerse: cada línea por separado, unido con un
# espacio (`Calle Olivo<br>10` es un domicilio) y unido sin nada. Sobra alguna lectura; no falta ninguna.
BLOQUE = {"address", "article", "aside", "base", "blockquote", "body", "button", "caption", "col", "colgroup",
          "dd", "details", "dialog", "div", "dl", "dt", "fieldset", "figcaption", "figure", "footer", "form", "h1",
          "h2", "h3", "h4", "h5", "h6", "head", "header", "hgroup", "hr", "html", "iframe", "img", "input", "legend",
          "li", "link", "main", "menu", "meta", "nav", "noscript", "ol", "optgroup", "option", "p", "pre", "script",
          "search", "section", "select", "style", "summary", "table", "tbody", "td", "template", "textarea", "tfoot",
          "th", "thead", "title", "tr", "ul"}
SIN_TEXTO = {"script", "style", "template"}
ATRIBUTOS = {"content", "alt", "title", "aria-label", "placeholder", "value"}


class Texto(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.lineas, self.actual, self.mudo, self.visibles, self.cabecera = [], [], [], 0, 0
        self.partes, self.autocierre = [], False

    def corta(self):
        partes = [p for p in (" ".join("".join(t).split()) for t in self.partes + [self.actual]) if p]
        lecturas = partes if len(partes) < 2 else partes + [" ".join(partes), "".join(partes)]
        for linea in dict.fromkeys(lecturas):
            self.lineas.append(linea)
        # El título y lo demás de la cabecera se escanean, pero no son texto del cuerpo de la página.
        self.visibles += bool(partes) and not self.cabecera
        self.partes, self.actual = [], []

    def handle_starttag(self, tag, attrs):
        if tag in BLOQUE:
            self.corta()
        if tag == "br" and not self.mudo:
            self.partes.append(self.actual)
            self.actual = []
        if tag in SIN_TEXTO:
            self.mudo.append(tag)
        if tag == "head":
            self.cabecera += 1
        for nombre, valor in attrs:
            if nombre in ATRIBUTOS and valor and " ".join(valor.split()):
                self.lineas.append(" ".join(valor.split()))

    def handle_startendtag(self, tag, attrs):
        # En HTML `<template/>`, `<script/>` y `<style/>` no se cierran solos y el navegador calla lo que sigue; dentro
        # de un SVG sí se cierran, salvo en sus islas de HTML. No se interpreta: la página no pasa.
        if tag in SIN_TEXTO:
            self.autocierre = True
            return
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag in BLOQUE:
            self.corta()
        # Solo su propia etiqueta cierra un bloque sin texto: `</style>` no cierra un `<template>`.
        if self.mudo and tag == self.mudo[-1]:
            self.mudo.pop()
        if tag == "head" and self.cabecera:
            self.cabecera -= 1

    def handle_data(self, data):
        if not self.mudo:
            self.actual.append(data)


def lee(html: str) -> Texto:
    parser = Texto()
    parser.feed(html)
    parser.close()
    parser.corta()
    return parser


def texto(html: str) -> list[str]:
    return lee(html).lineas


def main(rutas):
    # --origenes RUTA: en la línea N de RUTA, la página de la que sale la línea N de la salida.
    origenes = None
    if rutas[:1] == ["--origenes"]:
        # El mapa no puede ser una de las entradas: abrirlo para escribir la vaciaría.
        if any(os.path.exists(rutas[1]) and os.path.exists(r) and os.path.samefile(rutas[1], r) for r in rutas[2:]):
            print("--origenes no puede ser un fichero de entrada", file=sys.stderr)
            return 1
        origenes, rutas = open(rutas[1], "w", encoding="utf-8"), rutas[2:]
    vacias, sin_cerrar = [], []
    for ruta in rutas:
        with open(ruta, encoding="utf-8") as f:
            pagina = lee(f.read())
        # Un bloque por línea: `publicar.sh` escanea cada línea por separado, así el final de un bloque y el
        # principio del siguiente no se leen juntos.
        if pagina.lineas:
            print("\n".join(pagina.lineas))
        if origenes:
            for _ in pagina.lineas:
                print(f"página {ruta}", file=origenes)
        # Los metadatos de la cabecera no cuentan: tiene que haber texto en el cuerpo.
        if not pagina.visibles:
            vacias.append(ruta)
        # Un `<template>`, `<script>` o `<style>` sin cerrar calla todo lo que le sigue: ese texto no se habría leído.
        if pagina.mudo or pagina.autocierre:
            sin_cerrar.append(ruta)
    if origenes:
        origenes.close()
    for ruta in vacias:
        print(f"texto_html: {ruta} no tiene texto visible", file=sys.stderr)
    for ruta in sin_cerrar:
        print(f"texto_html: {ruta} deja sin cerrar, o abre con «/>», un bloque sin texto (template, script o style)", file=sys.stderr)
    # Sin páginas, o con una de la que no sale todo, el escáner no habría leído lo que se publica.
    return 1 if vacias or sin_cerrar or not rutas else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
