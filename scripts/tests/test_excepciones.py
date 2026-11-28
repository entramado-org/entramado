"""Titulares aprobados uno a uno (datos/excepciones.yaml) y avisos que dicen de dónde sale el hallazgo."""
import contextlib
import html
import io
import json
import os
import pathlib
import sys
import tempfile
import unittest

import yaml

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pii_tree_scan as scan  # noqa: E402
import texto_html  # noqa: E402
import texto_publicado  # noqa: E402
import validar_datos  # noqa: E402

MATRICULA = "Elecciones de 2023 PSC y Junts negocian"
DOMICILIO = "El juez cita a la cúpula en la calle Ferraz, 70"
COMILLAS = "El 'pacto' de 2018 PNV-PSOE \"sigue vivo\""


def _run(tmp: str, texto: str, excepciones: list | None, *flags: str, nombre: str = "texto.txt") -> tuple[int, str]:
    ruta = os.path.join(tmp, nombre)
    with open(ruta, "w", encoding="utf-8") as f:
        f.write(texto)
    args = ["--strict", *flags]
    if "--whole-line" in flags and "--origins" not in flags:
        # como en publicar.sh: cada línea del volcado es el titular de un ítem del feed
        origen = os.path.join(tmp, "origen_auto.txt")
        with open(origen, "w", encoding="utf-8") as f:
            f.writelines(f"datos/feed.yaml: items › {n} › titulo\n" for n, _ in enumerate(texto.splitlines(), 1))
        args += ["--origins", origen]
    if excepciones is not None:
        aprobadas = os.path.join(tmp, "excepciones.yaml")
        with open(aprobadas, "w", encoding="utf-8") as f:
            yaml.safe_dump({"excepciones": excepciones}, f, allow_unicode=True)
        args += ["--exceptions", aprobadas]
    salida = io.StringIO()
    with contextlib.redirect_stdout(salida):
        try:
            code = scan.main([*args, ruta])
        except SystemExit as e:
            code, _ = 1, print(e)
    return code, salida.getvalue()


class Excepciones(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = self._tmp.name

    def test_los_titulares_de_ejemplo_fallan_sin_excepcion(self):
        for titular, etiqueta in ((MATRICULA, "matrícula"), (DOMICILIO, "domicilio"), (COMILLAS, "matrícula")):
            with self.subTest(titular):
                code, salida = _run(self.tmp, titular + "\n", [], "--by-line")
                self.assertEqual(code, 1)
                self.assertIn(f"[{etiqueta}]", salida)
                self.assertIn("datos/excepciones.yaml", salida)

    def test_un_titular_aprobado_pasa_como_lo_escriba_el_sitio(self):
        una = json.dumps(COMILLAS, ensure_ascii=False)[1:-1]
        formas = [f"<h3>{html.escape(COMILLAS)}</h3>", f'{{"titulo":"{una}"}}',
                  'push([1,"' + json.dumps(una, ensure_ascii=False)[1:-1] + '"])']
        for forma in formas:
            with self.subTest(forma):
                self.assertEqual(_run(self.tmp, forma + "\n", [], )[0], 1)
                self.assertEqual(_run(self.tmp, forma + "\n", [{"titulo": COMILLAS, "etiquetas": ["matrícula"]}])[0], 0)

    def test_la_excepcion_no_cubre_lo_que_hay_al_lado(self):
        aprobado = [{"titulo": MATRICULA, "etiquetas": ["matrícula"]}]
        self.assertEqual(_run(self.tmp, MATRICULA + "\n", aprobado, "--by-line", "--whole-line")[0], 0)
        # suelto en una línea que no es ni un campo ni el texto entero de un elemento o de una cadena
        self.assertEqual(_run(self.tmp, MATRICULA + "\n", aprobado, "--by-line")[0], 1)
        for texto in (MATRICULA + " en la Calle Olivo 10, 2º B\n", MATRICULA + "\n" + DOMICILIO + "\n",
                      MATRICULA.replace("2023", "2024") + "\n"):
            with self.subTest(texto):
                self.assertEqual(_run(self.tmp, texto, aprobado, "--by-line", "--whole-line")[0], 1)

    def test_otro_portal_un_piso_u_otro_campo_no_heredan_la_excepcion(self):
        aprobado = [{"titulo": DOMICILIO, "etiquetas": ["domicilio"]}]
        self.assertEqual(_run(self.tmp, DOMICILIO + "\n", aprobado, "--by-line", "--whole-line")[0], 0)
        self.assertEqual(_run(self.tmp, f"<h3>{DOMICILIO}</h3>\n", aprobado)[0], 0)
        for texto in (DOMICILIO + "1", DOMICILIO + ", 2º B", DOMICILIO + " bis, escalera 2"):
            with self.subTest(texto):
                # ni como campo de los datos ni dentro de una página
                self.assertEqual(_run(self.tmp, texto + "\n", aprobado, "--by-line", "--whole-line")[0], 1)
                if scan.scan_text("", texto)[0].end > len(DOMICILIO):
                    self.assertEqual(_run(self.tmp, f"<h3>{texto}</h3>\n", aprobado)[0], 1)
        # el titular aprobado, dentro de otro campo de los datos
        self.assertEqual(_run(self.tmp, "Nota: " + DOMICILIO + "\n", aprobado, "--by-line", "--whole-line")[0], 1)

    def test_el_titular_aprobado_tal_como_lo_escribe_la_hidratacion_de_next(self):
        titular = "Elecciones de 2023 PSC & Junts <negocian>"
        aprobado = [{"titulo": titular, "etiquetas": ["matrícula"]}]
        una = json.dumps(titular, ensure_ascii=False)[1:-1].replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
        for forma in (f'{{"titulo":"{una}"}}', 'push([1,"' + json.dumps(una)[1:-1] + '"])', f"<h3>{html.escape(titular)}</h3>"):
            with self.subTest(forma):
                self.assertEqual(_run(self.tmp, forma + "\n", [])[0], 1)
                self.assertEqual(_run(self.tmp, forma + "\n", aprobado)[0], 0)

    def test_un_yaml_roto_no_copia_el_titular_al_aviso(self):
        roto = "excepciones:\n- titulo: Marcador secreto: " + MATRICULA + "\n  etiquetas: [matrícula]\n"
        carpeta = pathlib.Path(self.tmp)
        (carpeta / "excepciones.yaml").write_text(roto, encoding="utf-8")
        (carpeta / "texto.txt").write_text("nada\n", encoding="utf-8")
        salida = io.StringIO()
        with contextlib.redirect_stdout(salida), contextlib.redirect_stderr(salida):
            with self.assertRaises(SystemExit) as e:
                scan.main(["--strict", "--exceptions", str(carpeta / "excepciones.yaml"), str(carpeta / "texto.txt")])
        self.assertNotIn("Marcador", salida.getvalue() + str(e.exception))
        self.assertIn("línea 2", str(e.exception))
        (carpeta / "medios.yaml").write_text("medios:\n- www.example.org\n", encoding="utf-8")
        (carpeta / "feed.yaml").write_text(yaml.safe_dump({"items": [{"iso": "2026-01-02", "titulo": MATRICULA, "medio": "E", "url": "https://www.example.org/pieza-uno"}]}, allow_unicode=True), encoding="utf-8")
        with self.assertRaises(SystemExit) as e:
            validar_datos.validar(str(carpeta / "feed.yaml"))
        self.assertNotIn("Marcador", str(e.exception))
        self.assertIn("línea 2", str(e.exception))

    def test_una_segunda_direccion_con_el_mismo_valor_no_se_pierde(self):
        aprobado = [{"titulo": "Obras en la calle Valle Verde, 10", "etiquetas": ["domicilio"]}]
        pagina = "<p>Obras en la calle Valle Verde, 10</p><p>Sede en la calle Valleverde, 10</p>\n"
        self.assertEqual(_run(self.tmp, "<p>Obras en la calle Valle Verde, 10</p>\n", aprobado)[0], 0)
        self.assertEqual(_run(self.tmp, pagina, aprobado)[0], 1)
        self.assertEqual(_run(self.tmp, "<p>Obras en la calle Valle Verde, 10</p><p>Obras en la calle Valle Verde, 10 bis</p>\n", aprobado)[0], 1)

    def test_el_titular_aprobado_solo_vale_entero_y_en_un_titular(self):
        aprobado = [{"titulo": DOMICILIO, "etiquetas": ["domicilio"]}]
        # ampliado dentro de un elemento o de una cadena: el tramo señalado es el mismo, pero ya no es el titular
        for texto in (f"<h3>{DOMICILIO} bis, escalera 2</h3>", f"<p>Reside en {DOMICILIO}</p>", f'{{"t":"{DOMICILIO} bis"}}'):
            with self.subTest(texto):
                self.assertEqual(_run(self.tmp, texto + "\n", aprobado)[0], 1)
        # en los datos, el mismo texto en un campo que no es el titular de un ítem
        origen = os.path.join(self.tmp, "origen.txt")
        for donde, esperado in (("datos/feed.yaml: items › 3 › titulo", 0), ("datos/feed.yaml: items › 3 › medio", 1),
                                ("datos/documentos.yaml: documentos › 1 › titulo", 1)):
            with self.subTest(donde):
                with open(origen, "w", encoding="utf-8") as f:
                    f.write(donde + "\n")
                code = _run(self.tmp, DOMICILIO + "\n", aprobado, "--by-line", "--whole-line", "--origins", origen)[0]
                self.assertEqual(code, esperado)

    def test_una_cadena_que_sigue_tras_un_escape_no_es_el_titular(self):
        aprobado = [{"titulo": DOMICILIO, "etiquetas": ["domicilio"]}]
        una = '{"children":"' + DOMICILIO + '"}'
        self.assertEqual(_run(self.tmp, una + "\n", aprobado)[0], 0)
        self.assertEqual(_run(self.tmp, "push([1," + json.dumps(una, ensure_ascii=False) + "])\n", aprobado)[0], 0)
        larga = '{"children":"' + DOMICILIO + '\\n2º B"}'
        for texto in (larga, "push([1," + json.dumps(larga, ensure_ascii=False) + "])", '{"children":"' + DOMICILIO + '\\u0020bis"}'):
            with self.subTest(texto):
                self.assertEqual(_run(self.tmp, texto + "\n", aprobado)[0], 1)

    def test_una_cita_entre_comillas_dentro_de_un_texto_no_es_el_titular(self):
        aprobado = [{"titulo": DOMICILIO, "etiquetas": ["domicilio"]}]
        cita = json.dumps({"description": f'Dijo "{DOMICILIO}" y añadió que vive allí'}, ensure_ascii=False, separators=(",", ":"))
        for texto in (f'<script type="application/ld+json">{cita}</script>', "push([1," + json.dumps(cita, ensure_ascii=False) + "])"):
            with self.subTest(texto):
                self.assertEqual(_run(self.tmp, texto + "\n", aprobado)[0], 1)

    def test_un_titular_que_empieza_por_dolar_como_lo_escribe_react(self):
        titular = "$100 millones y la sede de la calle Ferraz, 70"
        aprobado = [{"titulo": titular, "etiquetas": ["domicilio"]}]
        for forma in ('{"children":"$' + titular + '"}', '{"children":"' + titular + '"}', f"<span>{titular}</span>"):
            with self.subTest(forma):
                self.assertEqual(_run(self.tmp, forma + "\n", [])[0], 1)
                self.assertEqual(_run(self.tmp, forma + "\n", aprobado)[0], 0)

    def test_una_clave_que_es_un_titular_no_llega_al_aviso(self):
        carpeta = pathlib.Path(self.tmp)
        (carpeta / "medios.yaml").write_text("medios:\n- www.example.org\n", encoding="utf-8")
        (carpeta / "feed.yaml").write_text(
            "items:\n- iso: '2026-01-02'\n  Titular de prueba en la calle Olmo, 5: resto\n  medio: E\n  url: https://www.example.org/pieza-uno\n  sobra: x\n",
            encoding="utf-8")
        errores = "\n".join(validar_datos.validar(str(carpeta / "feed.yaml")))
        self.assertNotIn("Olmo", errores)
        self.assertIn("campo no permitido «sobra»", errores)
        (carpeta / "feed.yaml").write_text(yaml.safe_dump({"items": [{"iso": "2026-01-02", "titulo": ["a"], "medio": "E", "url": "https://www.example.org/pieza-uno"}]}), encoding="utf-8")
        (carpeta / "excepciones.yaml").write_text(yaml.safe_dump({"excepciones": [{"titulo": ["a"], "etiquetas": ["domicilio"]}]}), encoding="utf-8")
        self.assertTrue(validar_datos.validar(str(carpeta / "feed.yaml")))

    def test_una_aprobacion_de_matricula_no_silencia_un_domicilio(self):
        titular = "Ferraz, 70: las claves de 2023 PSC"
        aprobado = [{"titulo": titular, "etiquetas": ["matrícula"]}]
        self.assertEqual(_run(self.tmp, titular + "\n", aprobado, "--by-line", "--whole-line")[0], 0)
        code, salida = _run(self.tmp, f"<p>Reside en {titular}</p>\n", aprobado)
        self.assertEqual(code, 1)
        self.assertIn("[domicilio]", salida)

    def test_comillas_y_ampersand_en_el_orden_en_que_escribe_next(self):
        titular = "Acto en la calle d'Artagnan, 7: \"A & B\""
        aprobado = [{"titulo": titular, "etiquetas": ["domicilio"]}]

        def next_js(s):
            return s.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")

        carga = json.dumps(json.dumps({"children": titular}, ensure_ascii=False, separators=(",", ":")), ensure_ascii=False)
        forma = "<script>self.__next_f.push([1," + next_js(carga) + "])</script>"
        self.assertEqual(_run(self.tmp, forma + "\n", [])[0], 1)
        self.assertEqual(_run(self.tmp, forma + "\n", aprobado)[0], 0)

    def test_un_escalar_que_no_convierte_no_copia_su_texto_al_aviso(self):
        roto = "excepciones:\n- titulo: !!int Marcador privado\n  etiquetas: [matrícula]\n"
        carpeta = pathlib.Path(self.tmp)
        (carpeta / "excepciones.yaml").write_text(roto, encoding="utf-8")
        (carpeta / "texto.txt").write_text("nada\n", encoding="utf-8")
        (carpeta / "medios.yaml").write_text("medios:\n- www.example.org\n", encoding="utf-8")
        (carpeta / "feed.yaml").write_text("items:\n- titulo: !!int Marcador privado\n", encoding="utf-8")
        for llamada in (lambda: scan.main(["--strict", "--exceptions", str(carpeta / "excepciones.yaml"), str(carpeta / "texto.txt")]),
                        lambda: validar_datos.validar(str(carpeta / "feed.yaml"))):
            salida = io.StringIO()
            with contextlib.redirect_stdout(salida), contextlib.redirect_stderr(salida):
                with self.assertRaises(SystemExit) as e:
                    llamada()
            self.assertNotIn("Marcador", salida.getvalue() + str(e.exception))

    def test_un_hallazgo_alto_junto_a_un_titular_aprobado_sigue_fallando(self):
        aprobado = [{"titulo": MATRICULA, "etiquetas": ["matrícula"]}]
        code, salida = _run(self.tmp, MATRICULA + ", llamó al " + "6" + "23456789\n", aprobado, "--by-line")
        self.assertEqual(code, 1)
        self.assertIn("ALTO", salida)

    def test_una_excepcion_que_no_hace_falta_o_no_coincide_se_rechaza(self):
        malas = [
            {"titulo": "El juez cita a declarar al exministro", "etiquetas": ["matrícula"]},  # no da ningún hallazgo
            {"titulo": MATRICULA, "etiquetas": ["domicilio"]},  # la etiqueta no es la que da
            {"titulo": MATRICULA, "etiquetas": ["domicilio", "matrícula"]},  # una de más
            {"titulo": MATRICULA + ", llamó al " + "6" + "23456789", "etiquetas": ["matrícula"]},  # lleva uno alto
            {"titulo": MATRICULA},
            {"titulo": MATRICULA, "etiquetas": ["matrícula"], "motivo": "x"},
        ]
        for mala in malas:
            with self.subTest(mala):
                code, salida = _run(self.tmp, "nada\n", [mala])
                self.assertEqual(code, 1)
                self.assertNotIn("Junts", salida)

    def test_el_validador_exige_el_titular_exacto_de_un_item(self):
        carpeta = pathlib.Path(self.tmp)
        (carpeta / "medios.yaml").write_text("medios:\n- www.example.org\n", encoding="utf-8")
        feed = {"items": [{"iso": "2026-01-02", "titulo": MATRICULA, "medio": "Ejemplo", "url": "https://www.example.org/pieza-uno"}]}
        (carpeta / "feed.yaml").write_text(yaml.safe_dump(feed, allow_unicode=True), encoding="utf-8")

        def errores(excepciones):
            (carpeta / "excepciones.yaml").write_text(yaml.safe_dump({"excepciones": excepciones}, allow_unicode=True), encoding="utf-8")
            return validar_datos.validar(str(carpeta / "feed.yaml"))

        self.assertEqual(errores([]), [])
        self.assertEqual(errores([{"titulo": MATRICULA, "etiquetas": ["matrícula"]}]), [])
        for mala in ([{"titulo": MATRICULA + ".", "etiquetas": ["matrícula"]}],
                     [{"titulo": MATRICULA, "etiquetas": ["DNI"]}],
                     [{"titulo": MATRICULA, "etiquetas": []}],
                     [{"titulo": MATRICULA, "etiquetas": ["matrícula"]}] * 2,
                     [{"titulo": MATRICULA}]):
            with self.subTest(mala):
                self.assertTrue(errores(mala))


class Origenes(unittest.TestCase):
    def test_el_aviso_dice_el_campo_y_no_la_linea_del_volcado(self):
        with tempfile.TemporaryDirectory() as tmp:
            feed = os.path.join(tmp, "feed.yaml")
            with open(feed, "w", encoding="utf-8") as f:
                yaml.safe_dump({"items": [{"titulo": "Uno", "medio": "M"}, {"titulo": MATRICULA, "medio": "M"}]}, f, allow_unicode=True)
            origen, volcado = os.path.join(tmp, "origen.txt"), io.StringIO()
            with contextlib.redirect_stdout(volcado):
                self.assertEqual(texto_publicado.main(["--origenes", origen, feed]), 0)
            self.assertEqual(volcado.getvalue().splitlines(), ["M", "Uno", "M", MATRICULA])
            code, salida = _run(tmp, volcado.getvalue(), [], "--by-line", "--origins", origen)
            self.assertEqual(code, 1)
            self.assertIn(f"bajo  {feed}: items › 2 › titulo  [matrícula]", salida)
            self.assertNotIn("texto.txt", salida)

    def test_un_fichero_de_origenes_que_no_cuadra_falla(self):
        with tempfile.TemporaryDirectory() as tmp:
            origen = os.path.join(tmp, "origen.txt")
            with open(origen, "w", encoding="utf-8") as f:
                f.write("una sola línea\n")
            self.assertEqual(_run(tmp, "dos\nlíneas\n", None, "--by-line", "--origins", origen)[0], 1)

    def test_el_volcado_no_vale_como_mapa_ni_un_volcado_vacio(self):
        with tempfile.TemporaryDirectory() as tmp:
            volcado = os.path.join(tmp, "texto.txt")
            code, salida = _run(tmp, MATRICULA + "\n", None, "--by-line", "--origins", volcado)
            self.assertEqual(code, 1)
            self.assertNotIn("Junts", salida)
            copia = os.path.join(tmp, "copia.txt")  # un mapa que no tiene forma de mapa
            with open(copia, "w", encoding="utf-8") as f:
                f.write(MATRICULA + "\n")
            code, salida = _run(tmp, MATRICULA + "\n", None, "--by-line", "--origins", copia)
            self.assertEqual(code, 1)
            self.assertNotIn("Junts", salida)
            vacio = os.path.join(tmp, "vacio.txt")
            open(vacio, "w").close()
            self.assertEqual(_run(tmp, "", None, "--by-line", "--origins", vacio)[0], 1)

    def test_un_origen_con_un_identificador_en_la_ruta_se_rechaza(self):
        with tempfile.TemporaryDirectory() as tmp:
            origen = os.path.join(tmp, "origen.txt")
            telefono = "6" + "23456789"
            with open(origen, "w", encoding="utf-8") as f:
                f.write(f"página out/ficha_{telefono}.html\n")
            code, salida = _run(tmp, MATRICULA + "\n", None, "--by-line", "--origins", origen)
            self.assertEqual(code, 1)
            self.assertNotIn(telefono, salida)

    def test_un_origen_con_un_identificador_como_campo_se_rechaza(self):
        with tempfile.TemporaryDirectory() as tmp:
            origen = os.path.join(tmp, "origen.txt")
            telefono = "6" + "23456789"
            with open(origen, "w", encoding="utf-8") as f:
                f.write(f"datos/feed.yaml: items › 1 › usuario{'gmail'}com\n")
            code, salida = _run(tmp, "llamó al " + telefono + "\n", None, "--by-line", "--origins", origen)
            self.assertEqual(code, 1)
            self.assertNotIn("usuario", salida)

    def test_un_binario_aprobado_no_vale_como_volcado_con_o_sin_mapa(self):
        imagen = os.path.join(scan.ROOT, "web", "app", "opengraph-image.png")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(scan.main(["--strict", "--by-line", imagen]), 1)

    def test_un_binario_aprobado_no_vale_como_volcado(self):
        with tempfile.TemporaryDirectory() as tmp:
            origen = os.path.join(tmp, "origen.txt")
            with open(origen, "w", encoding="utf-8") as f:
                f.write("datos/feed.yaml: items › 1 › titulo\n")
            imagen = os.path.join(scan.ROOT, "web", "app", "opengraph-image.png")
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(scan.main(["--strict", "--by-line", "--origins", origen, imagen]), 1)

    def test_un_volcado_con_solo_la_marca_utf8_no_pasa(self):
        with tempfile.TemporaryDirectory() as tmp:
            origen, volcado = os.path.join(tmp, "origen.txt"), os.path.join(tmp, "volcado.txt")
            with open(origen, "w", encoding="utf-8") as f:
                f.write("datos/feed.yaml: items › 1 › titulo\n")
            with open(volcado, "wb") as f:
                f.write(b"\xef\xbb\xbf")
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(scan.main(["--strict", "--by-line", "--origins", origen, volcado]), 1)

    def test_el_mapa_no_puede_ser_una_entrada_y_sin_campos_falla(self):
        with tempfile.TemporaryDirectory() as tmp:
            feed = os.path.join(tmp, "feed.yaml")
            with open(feed, "w", encoding="utf-8") as f:
                f.write("items:\n- titulo: Uno\n")
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(texto_publicado.main(["--origenes", feed, feed]), 1)
                self.assertEqual(texto_html.main(["--origenes", feed, feed]), 1)
            with open(feed, encoding="utf-8") as f:
                self.assertIn("Uno", f.read())
            vacio = os.path.join(tmp, "vacio.yaml")
            with open(vacio, "w", encoding="utf-8") as f:
                f.write("items: []\n")
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(texto_publicado.main([vacio]), 1)

    def test_las_paginas_dicen_de_que_pagina_sale_cada_linea(self):
        with tempfile.TemporaryDirectory() as tmp:
            pagina, origen = os.path.join(tmp, "p.html"), os.path.join(tmp, "origen.txt")
            with open(pagina, "w", encoding="utf-8") as f:
                f.write('<html><head><title>T</title></head><body><p>Uno</p><img alt="Dos"><p>Tres</p></body></html>')
            volcado = io.StringIO()
            with contextlib.redirect_stdout(volcado):
                self.assertEqual(texto_html.main(["--origenes", origen, pagina]), 0)
            with open(origen, encoding="utf-8") as f:
                self.assertEqual(f.read().splitlines(), [f"página {pagina}"] * len(volcado.getvalue().splitlines()))


if __name__ == "__main__":
    unittest.main()
