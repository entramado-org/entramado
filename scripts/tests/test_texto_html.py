"""El texto visible de una página construida llega entero al escáner, aunque el HTML lo reparta entre etiquetas."""
import importlib.util
import os
import sys
import unittest

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(AQUI, ".."))
import texto_html  # noqa: E402

_spec = importlib.util.spec_from_file_location("pii_tree_scan_html", os.path.join(AQUI, "..", "pii_tree_scan.py"))
scan = importlib.util.module_from_spec(_spec)
sys.modules["pii_tree_scan_html"] = scan
_spec.loader.exec_module(scan)


class TextoVisible(unittest.TestCase):
    def test_las_etiquetas_en_linea_no_parten_la_frase(self):
        html = "<p>Vive en la Calle <strong>Olivo</strong> 10</p><p>Otra frase</p>"
        self.assertEqual(texto_html.texto(html), ["Vive en la Calle Olivo 10", "Otra frase"])
        self.assertEqual(scan.scan_text("p.html", html), [])
        hits = scan.scan_text("p.txt", "\n".join(texto_html.texto(html)))
        self.assertEqual([h.label for h in hits], ["domicilio"])

    def test_cualquier_etiqueta_que_no_sea_de_bloque_va_en_linea(self):
        for etiqueta in ("ins", "del", "kbd", "font", "mi-etiqueta"):
            with self.subTest(etiqueta):
                html = f"<p>Calle <{etiqueta}>Olivo</{etiqueta}> 10</p><p>Otra frase</p>"
                self.assertEqual(texto_html.texto(html), ["Calle Olivo 10", "Otra frase"])

    def test_un_salto_opcional_no_parte_un_numero(self):
        # Los grupos se unen aquí: este fichero también pasa por el escáner y no lleva un número entero escrito.
        grupos = ["600", "111", "222"]
        self.assertEqual(texto_html.texto("<p>Llama al " + "<wbr>".join(grupos) + "</p>"), ["Llama al " + "".join(grupos)])

    def test_un_bloque_con_saltos_sale_en_todas_sus_lecturas(self):
        html = "<p>Vive en la Calle Olivo<br>10</p><p>Otra frase</p>"
        self.assertEqual(texto_html.texto(html), ["Vive en la Calle Olivo", "10", "Vive en la Calle Olivo 10",
                                                  "Vive en la Calle Olivo10", "Otra frase"])
        self.assertIn("domicilio", self._etiquetas(html))
        # El domicilio de la primera línea no se pierde porque la segunda lo haga parecer una fecha.
        self.assertIn("domicilio", self._etiquetas("<p>Calle <b>Olivo</b> 10<br>de mayo a septiembre</p>"))
        # Un salto que el navegador no dibuja: la lectura unida sin espacio también sale.
        self.assertIn("PlazaNet 10", texto_html.texto("<p>Plaza<span hidden><br></span>Net 10</p>"))
        self.assertEqual(texto_html.texto("<p>Una<br><br>Una</p>"), ["Una", "Una Una", "UnaUna"])

    def _etiquetas(self, html: str) -> list[str]:
        return [h.label for linea in texto_html.texto(html) for h in scan.scan_text("p.txt", linea)]

    def test_el_codigo_no_sale_y_los_atributos_visibles_si(self):
        html = '<head><meta name="description" content="Una descripción"><script>var a = "no";</script></head><img alt="Una imagen">'
        self.assertEqual(texto_html.texto(html), ["Una descripción", "Una imagen"])


class Lote(unittest.TestCase):
    def _main(self, paginas: dict[str, str]) -> int:
        import contextlib
        import io
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            rutas = []
            for nombre, html in paginas.items():
                rutas.append(os.path.join(tmp, nombre))
                with open(rutas[-1], "w", encoding="utf-8") as f:
                    f.write(html)
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                return texto_html.main(rutas)

    def test_una_pagina_sin_texto_falla_aunque_otra_lo_tenga(self):
        self.assertEqual(self._main({"a.html": "<p>Texto</p>"}), 0)
        self.assertEqual(self._main({"a.html": "<p>Texto</p>", "b.html": "<script>var a;</script>"}), 1)
        self.assertEqual(self._main({}), 1)
        self.assertEqual(self._main({"a.html": '<head><meta name="viewport" content="width=device-width"></head><body></body>'}), 1)
        self.assertEqual(self._main({"a.html": "<head><title>Portada</title></head><body></body>"}), 1)
        self.assertEqual(self._main({"a.html": "<head><title>Portada</title></head><body><p>Texto</p></body>"}), 0)

    def test_un_bloque_sin_texto_que_no_se_cierra_falla(self):
        self.assertEqual(self._main({"a.html": "<p>Texto</p><template><p>x</p></template><p>Más</p>"}), 0)
        for etiqueta in ("template", "style"):
            with self.subTest(etiqueta):
                self.assertEqual(self._main({"a.html": f"<p>Texto</p><{etiqueta}><p>x</p><p>No leído</p>"}), 1)
        # El cierre de otra etiqueta no cierra el bloque.
        self.assertEqual(self._main({"a.html": "<p>Texto</p><template>No leído</style><p>Tampoco</p>"}), 1)
        self.assertEqual(texto_html.texto("<p>Texto</p><template><template>a</template>b</template><p>Más</p>"), ["Texto", "Más"])
        # Tampoco dentro de un SVG, donde depende de si está en una isla de HTML: no se interpreta.
        self.assertEqual(self._main({"a.html": "<body><svg><foreignObject><template/><p>Texto</p></foreignObject></svg></body>"}), 1)
        self.assertEqual(self._main({"a.html": '<body><script/>const s = "<template>";</script><p>Texto</p></body>'}), 1)
        # `/>` no cierra estos elementos: lo que sigue queda dentro y no se muestra.
        for etiqueta in ("template", "script", "style"):
            with self.subTest(autocierre=etiqueta):
                self.assertEqual(self._main({"a.html": f"<body><{etiqueta}/><p>Texto</p></body>"}), 1)
                self.assertEqual(self._main({"a.html": f"<body><p>Antes</p><{etiqueta}/><p>Texto</p></body>"}), 1)

    def _escanea(self, html: str) -> list[str]:
        import contextlib
        import io
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            ruta = os.path.join(tmp, "a.html")
            with open(ruta, "w", encoding="utf-8") as f:
                f.write(html)
            salida = io.StringIO()
            with contextlib.redirect_stdout(salida):
                self.assertEqual(texto_html.main([ruta]), 0)
        return [h.label for linea in salida.getvalue().splitlines() for h in scan.scan_text("p.txt", linea)]

    def test_dos_parrafos_no_forman_un_domicilio_y_uno_solo_si(self):
        self.assertEqual(self._escanea("<p>Inauguran una oficina en la Calle Mayor</p><p>Núm. 10 del boletín oficial</p>"), [])
        self.assertEqual(self._escanea("<p>Población residente en 2025</p><p>Datos del padrón</p>"), [])
        self.assertEqual(self._escanea("<p>Inauguran una oficina en la Calle <b>Mayor</b>, núm. 10</p>"), ["domicilio"])
        self.assertEqual(self._escanea("<head><title>Vive en la Calle Mayor, núm. 10</title></head><body><p>Texto</p></body>"), ["domicilio"])

    def test_el_final_de_un_bloque_y_el_principio_del_siguiente_no_forman_un_domicilio(self):
        import contextlib
        import io
        import tempfile
        html = "<li><a>Abren una oficina en la Calle Mayor</a></li><li><time>25 nov 2026</time><a>Otro titular</a></li>"
        with tempfile.TemporaryDirectory() as tmp:
            ruta = os.path.join(tmp, "a.html")
            with open(ruta, "w", encoding="utf-8") as f:
                f.write(html)
            salida = io.StringIO()
            with contextlib.redirect_stdout(salida):
                self.assertEqual(texto_html.main([ruta]), 0)
        self.assertEqual([h for linea in salida.getvalue().splitlines() for h in scan.scan_text("p.txt", linea)], [])
        # Control: pegados con un solo salto, el escáner sí los leería como calle y número.
        self.assertEqual([h.label for h in scan.scan_text("p.txt", "\n".join(texto_html.texto(html)))], ["domicilio"])


if __name__ == "__main__":
    unittest.main()
