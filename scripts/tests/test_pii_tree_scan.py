"""The whole-tree PII scanner (scripts/pii_tree_scan.py) must flag real-looking identifiers anywhere,
skip the known non-identifier shapes and accept only the synthetic fixtures by value."""
import contextlib
import importlib.util
import io
import os
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from unittest import mock

_SCRIPT = os.path.join(os.path.dirname(__file__), "..", "pii_tree_scan.py")
_spec = importlib.util.spec_from_file_location("pii_tree_scan", _SCRIPT)
scan = importlib.util.module_from_spec(_spec)
sys.modules["pii_tree_scan"] = scan  # dataclasses resolve annotations through sys.modules
_spec.loader.exec_module(scan)


def _j(*parts: str) -> str:
    """Values that must be FLAGGED are assembled at runtime: this file is part of the tracked tree the
    scanner checks in CI, so it must not contain a literal identifier-shaped string itself."""
    return "".join(parts)


DNI = _j("47.123.456", "-X")           # not the canonical fake, invalid control letter
PHONE = _j("+34 699 123", " 456")
JID = _j("3469912", "3456@s.whatsapp.net")
IBAN = _j("ES7620770024003102", "575766")
IMEI = _j("4901542032", "37518")
CADASTRAL = _j("7654321XY9876", "Z")
MAIL = _j("zz9pruebaficti", "cia hotm", "ail com")  # flattened like a generated vigía key


def _labels(text: str, high_only: bool = True):
    return sorted(h.label for h in scan.scan_text("f.yaml", text) if h.high or not high_only)


def _flagged(text: str):
    """High-severity labels with the synthetic allowlist switched off: the canonical fakes (valid check
    characters, nobody's identifier) then stand in for real values without this file carrying one."""
    with mock.patch.object(scan, "SYNTHETIC", set()):
        return _labels(text)


class HighSeverity(unittest.TestCase):
    def test_real_looking_identifiers_are_flagged(self):
        text = f"alias: {DNI}\ntel: {PHONE}\njid: {JID}\niban: {IBAN}\nimei: {IMEI}\nfinca: {CADASTRAL}\n"
        self.assertEqual(_labels(text), ["DNI", "IBAN", "IMEI", "referencia catastral", "teléfono", "teléfono"])

    def test_report_shows_the_masked_line_only(self):
        hits = scan.scan_text("f.yaml", f"alias: {DNI}\n")
        self.assertEqual(hits[0].line, 1)
        self.assertEqual(hits[0].masked, "alias: [DNI oculto]")

    def test_line_numbers(self):
        hits = scan.scan_text("f.yaml", f"a: 1\nb: 2\nc: {IBAN}\n")
        self.assertEqual([(h.line, h.label) for h in hits], [(3, "IBAN")])


class Allowlist(unittest.TestCase):
    def test_synthetic_fixtures_pass_by_value(self):
        text = ('redact_text("Nombre (12.345.678-Z), NIE X1234567L, ES9121000418450200051332, IMEI 356938035643809")\n'
                'redact_text("móvil núm. + 34 612 34 56 78")\n'
                'redact_text("34612345678@s.whatsapp.net")\n'
                'redact_text("parcela 1234567AB1234C")\n')
        self.assertEqual(_labels(text), [])

    def test_a_real_value_next_to_a_synthetic_one_still_fails(self):
        text = 'redact_text("12345678Z y ' + _j("47123456", "X") + '")\n'
        self.assertEqual(_labels(text), ["DNI"])


class FalsePositives(unittest.TestCase):
    def test_hashes_urls_and_file_numbers_are_skipped(self):
        text = ("unidad: 1079f9c890e045dfae6ec309323901376637c88b8ef941b385905e1313cd85d9\n"
                "- https://vlex.es/vid/763539769\n"
                "- https://www.canarias7.es/x/ramon-20250618202706-ntrc.html\n"
                "name: 2021/EA26/00001152E\n"
                "roundPrefix: 20260906-L\n")
        self.assertEqual(_labels(text), [])

    def test_offsets_survive_earlier_replacements(self):
        # The IBAN is masked first, which shifts the text; the URL after it must still be recognised as a URL.
        text = f"iban: {IBAN}\n- https://vlex.es/vid/763539769\n"
        self.assertEqual(_labels(text), ["IBAN"])


class LowSeverity(unittest.TestCase):
    def test_addresses_and_plates_are_low(self):
        hits = scan.scan_text("f.yaml", "domicilio: Calle Olivo 10, Madrid\nplaca 1234 BCD\n")
        self.assertEqual(sorted(h.label for h in hits), ["domicilio", "matrícula"])
        self.assertFalse(any(h.high for h in hits))


class Urls(unittest.TestCase):
    """Only the scheme, host and path of a URL are skipped; the markup around it, the query and the fragment
    are scanned."""

    def test_markup_next_to_a_url_is_scanned(self):
        self.assertEqual(_flagged('<a href="https://example.org/">12345678Z</a>\n'), ["DNI"])
        self.assertEqual(_flagged("[ficha](https://example.org/ficha)612345678\n"), ["teléfono"])
        self.assertEqual(_flagged("[12345678Z](https://example.org/ficha)\n"), ["DNI"])
        self.assertEqual(_flagged("<https://example.org/ficha>X1234567L\n"), ["NIE"])

    def test_query_and_fragment_are_scanned(self):
        self.assertEqual(_flagged("https://example.org/buscar?dni=12345678Z&tel=612345678\n"), ["DNI", "teléfono"])
        self.assertEqual(_flagged("https://example.org/ficha#612345678\n"), ["teléfono"])

    def test_the_masked_line_hides_an_identifier_in_a_query(self):
        with mock.patch.object(scan, "SYNTHETIC", set()):
            hits = scan.scan_text("f.md", "ver https://example.org/buscar?tel=612-34-56-78\n")
        self.assertEqual([h.masked for h in hits], ["ver https://example.org/buscar?tel=[teléfono oculto]"])

    def test_ids_in_a_path_or_a_boe_query_are_not_identifiers(self):
        text = ("- https://vlex.es/vid/763539769\n"
                "- https://www.boe.es/diario_boe/txt.php?id=BOE-A-2024-12345\n"
                "- https://contrataciondelestado.es/wps/poc?uri=deeplink:detalle_licitacion&idEvl=0gbqAWUeB9iXQV0W\n")
        self.assertEqual(_flagged(text), [])


class Formats(unittest.TestCase):
    """Identifiers written in lower case or grouped with dots, dashes or (non-breaking) spaces."""

    def test_grouped_phones(self):
        for phone in ("612-34-56-78", "612.345.678", "612 345 678", "612\u00a0345\u00a0678",
                      "612\u202f34\u202f56\u202f78", "+34 612-345-678", "0034.612.345.678"):
            with self.subTest(phone=phone):
                self.assertEqual(_flagged(f"móvil: {phone}\n"), ["teléfono"])

    def test_nie_with_dots_or_in_lower_case(self):
        for nie in ("X.1234567.L", "X-1.234.567-L", "x1234567l", "x-1234567-l"):
            with self.subTest(nie=nie):
                self.assertEqual(_flagged(f"nie: {nie}\n"), ["NIE"])

    def test_dni_and_iban_in_lower_case(self):
        for text, label in (("dni: 12345678z", "DNI"), ("dni: 12.345.678-z", "DNI"), ("dni: 12345678.Z", "DNI"),
                            ("iban: es9121000418450200051332", "IBAN"), ("iban: es91 2100 0418 4502 0005 1332", "IBAN")):
            with self.subTest(text=text):
                self.assertEqual(_flagged(text + "\n"), [label])

    def test_iban_grouped_with_non_breaking_spaces(self):
        for sep in ("\u00a0", "\u202f"):
            with self.subTest(sep=hex(ord(sep))):
                iban = sep.join(("ES91", "2100", "0418", "4502", "0005", "1332"))
                self.assertEqual(_flagged(f"iban: {iban}\n"), ["IBAN"])

    def test_formatted_synthetic_fixtures_stay_allowlisted(self):
        text = "612-34-56-78 · x-1.234.567-l · es91\u00a02100\u00a00418\u00a04502\u00a00005\u00a01332 · 12345678z\n"
        self.assertEqual(_labels(text), [])

    def test_a_hit_only_a_variant_finds_needs_a_valid_check_character(self):
        # 12345678 takes Z. As written, the API's upper-case shape is flagged whatever its letter; a letter
        # that only becomes a control letter once upper-cased must be the right one.
        self.assertEqual(_flagged("ref 12345678A\n"), ["DNI"])
        self.assertEqual(_flagged("ref 12345678a\n"), [])

    def test_the_masked_line_also_hides_a_shape_dropped_for_its_check_character(self):
        with mock.patch.object(scan, "SYNTHETIC", set()):
            hits = scan.scan_text("f.sh", "ids: dni-12345678z, 12345678a\n")
        self.assertEqual([(h.label, h.masked) for h in hits], [("DNI", "ids: dni-[DNI oculto], [DNI oculto]")])


class Mail(unittest.TestCase):
    """Personal e-mail addresses, also spelled out or flattened into a normalised key (07-10-2026: a flattened one,
    with no @ or dots, sat in a generated file where no rule could see it)."""

    SPELLINGS = ("usuario_ficticio@gmail.com", "USUARIO_FICTICIO@GMAIL.COM", "usuario_ficticio arroba gmail punto com",
                 "usuario_ficticio (at) gmail.com", "usuario_ficticio gmail com", "usuario_ficticiogmailcom")

    def test_every_spelling_is_flagged(self):
        for text in self.SPELLINGS:
            with self.subTest(text=text):
                self.assertEqual(_flagged(f"keys: [{text}]\n"), ["correo"])

    def test_the_synthetic_address_passes_by_value_in_every_spelling(self):
        self.assertEqual(_labels("".join(f"keys: [{text}]\n" for text in self.SPELLINGS)), [])

    def test_a_real_looking_address_fails(self):
        self.assertEqual(_labels(f'"keys": ["{MAIL}"]\n'), ["correo"])

    def test_every_provider_and_domain(self):
        for provider in ("gmail", "hotmail", "outlook", "yahoo", "protonmail", "icloud"):
            for tld in ("com", "es", "net"):
                with self.subTest(provider=provider, tld=tld):
                    self.assertEqual(_labels(_j("zz9pruebaficticia@", provider, ".", tld) + "\n"), ["correo"])

    def test_a_provider_without_a_mailbox_is_not_an_address(self):
        text = ("gmail.com\nGmail\n@gmail.com\nuna cuenta de Gmail\nescribió desde su cuenta gmail.com\n"
                "abc@gmail.com\nmail.yahoo.com\nhttps://outlook.live.com/mail/\nis_gmail_com = True\n")
        self.assertEqual(_flagged(text), [])

    def test_the_report_masks_the_address(self):
        hits = scan.scan_text("f.json", f'   "{MAIL}"\n')
        self.assertEqual([(h.label, h.masked) for h in hits], [("correo", '"[correo oculto]"')])

    def test_any_domain_written_with_an_at_is_flagged(self):
        for domain in ("telefonica.net", "empresa-ficticia.es", "despacho.abogados.com", "uni.edu"):
            with self.subTest(domain=domain):
                self.assertEqual(_labels(_j("zz9pruebaficticia@", domain) + "\n"), ["correo"])

    def test_project_fixture_and_jid_domains_are_not_personal_mailboxes(self):
        text = _j("contacto@", "entramado.org") + "\n" + _j("alguien@", "example.invalid") + "\n" + f"jid: {JID}\n"
        self.assertEqual(_labels(text), ["teléfono"])  # the JID is a phone number, caught as such; no "correo"


class NotIdentifiers(unittest.TestCase):
    """Negative controls: shapes the normalised variants must not turn into identifiers."""

    def test_amounts(self):
        text = ("importe: 600.000.000 €\n600.000.000 de euros\n€ 699.000.000\n$699.000.000\n6.500.000 €\n"
                "1.600.000.000\n600 millones\n699 000 000 euros\n699.000.000,50 EUR\n")
        self.assertEqual(_flagged(text), [])

    def test_dates(self):
        text = ("entre el 18.06.2021 y el 19.06.2021\ndel 18-06-2021 a 20-06-2021\n2021-06-18 y 2021-07-01\n"
                "2026-10-06T22:07:36Z\n")
        self.assertEqual(_flagged(text), [])

    def test_a_date_is_never_collapsed(self):
        # 01092025 takes P: joined, the date and the page reference would read as a DNI with a valid letter.
        self.assertEqual(_flagged("auto del 01-09-2025 p.12\nauto del 01.09.2025 p.12\n"), [])

    def test_ids_built_on_a_date(self):
        # Joined by the dash variant they would read as 14-digit IMEIs.
        text = "# run 20260622-153012\nentity_id: LegalCase:2023-11-20-004321\nname: 2023-11-20-004321/1\n"
        self.assertEqual(_flagged(text), [])

    def test_file_numbers(self):
        text = ("BOE-A-2024-12345\nECLI:ES:TS:2024:1234\nSTS 1234/2024\nId Cendoj: 28079120012024100123\n"
                "NIG 28079 43 2 2023 0012345\nexpediente 2021/EA26/00001152E\n")
        self.assertEqual(_flagged(text), [])

    def test_a_slugged_file_number_is_not_a_dni(self):
        # 00001152 takes W: once upper-cased, the tail of the slug reads as a DNI with a valid letter.
        self.assertEqual(_flagged('entity_id: "LegalCase:2021-ea26-00001152w"\n'), [])
        self.assertEqual(_flagged('entity_id: "LegalCase:2021-dni-12345678z"\n'), ["DNI"])

    def test_artifact_sizes_in_a_lockfile(self):
        text = ('wheels = [{ url = "https://files.pythonhosted.org/packages/x/torch-2.14.1-cp312.whl", '
                'size = 654321098, upload-time = "2026-09-30T10:00:00.123Z" }]\n')
        self.assertEqual(_flagged(text), [])

    def test_coordinates(self):
        self.assertEqual(_flagged("40.416775, -3.703790\n41.385064 2.173403\nlat: 40.4168 lon: -3.7038\n"), [])


class Files(unittest.TestCase):
    """Every file is read as text except the binary formats listed by extension; text that cannot be read
    fails the gate instead of being skipped."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def _write(self, name: str, data: bytes) -> str:
        with open(os.path.join(self.dir, name), "wb") as f:
            f.write(data)
        return name

    def _scan(self, *names: str):
        with mock.patch.object(scan, "SYNTHETIC", set()):
            return scan.scan_paths(list(names), root=self.dir)

    def test_utf16_latin1_svg_and_a_stray_nul_are_read(self):
        names = [self._write("a.txt", "Teléfono: 612345678\n".encode("utf-16")),
                 self._write("b.md", "Dirección y teléfono: 612345678\n".encode("latin-1")),
                 self._write("c.svg", b"<svg><text>12345678Z</text></svg>\n"),
                 self._write("d.tsx", b"const key = `${a}\x00${b}`; // 612345678\n")]
        result = self._scan(*names)
        self.assertEqual(sorted((h.path, h.label) for h in result.hits),
                         [("a.txt", "teléfono"), ("b.md", "teléfono"), ("c.svg", "DNI"), ("d.tsx", "teléfono")])
        self.assertEqual(result.analysed, Counter({"utf-8": 2, "utf-16": 1, "latin-1": 1}))
        self.assertEqual(result.unreadable, [])

    def test_binaries_are_skipped_by_extension_only(self):
        names = [self._write("x.pdf", b"%PDF-1.7\n\x00\x01\x02"),
                 self._write("y.png", b"\x89PNG\r\n\x1a\n\x00\x00"),
                 self._write("z.txt", "612345678\n".encode("utf-16-le")),  # UTF-16 without BOM
                 self._write("w.json", bytes(range(256)))]
        result = self._scan(*names)
        self.assertEqual(result.skipped, Counter({".pdf": 1, ".png": 1}))
        self.assertEqual(sorted(path for path, _ in result.unreadable), ["w.json", "z.txt"])
        self.assertEqual(result.hits, [])

    def test_an_unreadable_file_fails_the_gate_and_the_summary_counts_files(self):
        names = [self._write("ok.md", b"nada\n"), self._write("x.pdf", b"%PDF"),
                 self._write("z.txt", "hola\n".encode("utf-16-le"))]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = scan.main([os.path.join(self.dir, n) for n in names])
        self.assertEqual(code, 1)
        summary = out.getvalue()
        self.assertIn("z.txt", summary)
        self.assertIn("1 analizados", summary)
        self.assertIn("1 saltados (.pdf 1)", summary)
        self.assertIn("1 ilegibles", summary)


if __name__ == "__main__":
    unittest.main()


class Gate(unittest.TestCase):
    """What `main` lets through: the exit code is the gate of `publicar.sh` and of the CI."""

    def _main(self, files: dict[str, bytes], *flags: str) -> int:
        with tempfile.TemporaryDirectory() as tmp:
            for name, blob in files.items():
                os.makedirs(os.path.dirname(os.path.join(tmp, name)) or tmp, exist_ok=True)
                with open(os.path.join(tmp, name), "wb") as f:
                    f.write(blob)
            with contextlib.redirect_stdout(io.StringIO()):
                return scan.main([*flags, *(os.path.join(tmp, name) for name in files)])

    def _tree(self, files: dict[str, bytes]) -> int:
        """The whole-tree mode (no paths on the command line) over a made-up tree."""
        with mock.patch.object(scan, "tracked_files", lambda root: list(files)):
            with tempfile.TemporaryDirectory() as tmp:
                for name, blob in files.items():
                    os.makedirs(os.path.dirname(os.path.join(tmp, name)) or tmp, exist_ok=True)
                    with open(os.path.join(tmp, name), "wb") as f:
                        f.write(blob)
                real = scan.scan_paths
                with mock.patch.object(scan, "ROOT", tmp), contextlib.redirect_stdout(io.StringIO()), \
                        mock.patch.object(scan, "scan_paths", lambda paths, root=tmp, **kw: real(paths, root=tmp, **kw)):
                    return scan.main([])

    def test_an_address_passes_the_tree_scan_and_fails_the_strict_one(self):
        texto = {"texto.txt": "Vive en la Calle Olivo 10, Madrid\n".encode()}
        self.assertEqual(self._main(texto), 0)
        self.assertEqual(self._main(texto, "--strict"), 1)

    def test_clean_text_passes_the_strict_scan(self):
        self.assertEqual(self._main({"texto.txt": "El juez cita a declarar al exministro\n".encode()}, "--strict"), 0)

    def test_an_unexpected_binary_fails(self):
        self.assertEqual(self._tree({"datos/anexo.pdf": b"%PDF-1.7 cualquier cosa"}), 1)

    def test_an_approved_path_with_other_content_fails(self):
        self.assertEqual(self._tree({"web/app/opengraph-image.png": b"otra imagen"}), 1)

    def test_the_approved_binary_passes(self):
        blob = b"imagen aprobada"
        with mock.patch.dict(scan.APPROVED_BINARIES, {"web/app/opengraph-image.png": scan.hashlib.sha256(blob).hexdigest()}):
            self.assertEqual(self._tree({"web/app/opengraph-image.png": blob}), 0)

    def test_the_tree_admits_only_known_text_formats(self):
        bmp = b"BM" + (70).to_bytes(4, "little") + bytes(4) + (54).to_bytes(4, "little") + b"texto de una captura " * 3
        self.assertEqual(self._tree({"datos/feed.yaml": b"items: []\n"}), 0)
        self.assertEqual(self._tree({"datos/captura.bmp": bmp}), 1)
        self.assertEqual(self._tree({"datos/anexo": b"sin extension\n"}), 1)
        self.assertEqual(self._tree({"datos/anexo.pdf": b"%PDF-1.7"}), 1)


def _tar() -> bytes:
    import tarfile
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.USTAR_FORMAT) as tf:
        # Mostly printable bytes: the control-character filter alone must not be what rejects it.
        cuerpo = b"texto de un anexo " * 20000
        info = tarfile.TarInfo("anexo.txt")
        info.size = len(cuerpo)
        info.uname = info.gname = "usuario"
        tf.addfile(info, io.BytesIO(cuerpo))
    return buf.getvalue()


class Executable(unittest.TestCase):
    """The real exit code of the script, as `publicar.sh` calls it."""

    def _run(self, texto: str, *flags: str) -> int:
        with tempfile.TemporaryDirectory() as tmp:
            ruta = os.path.join(tmp, "texto.txt")
            with open(ruta, "w", encoding="utf-8") as f:
                f.write(texto)
            return subprocess.run([sys.executable, _SCRIPT, *flags, ruta], capture_output=True).returncode

    def test_strict_exit_codes(self):
        self.assertEqual(self._run("El juez cita a declarar al exministro\n", "--strict"), 0)
        self.assertEqual(self._run("Vive en la Calle Olivo 10, Madrid\n", "--strict"), 1)
        self.assertEqual(self._run("Vive en la Calle Olivo 10, Madrid\n"), 0)

    def test_a_file_that_does_not_exist_fails(self):
        self.assertEqual(subprocess.run([sys.executable, _SCRIPT, "--strict", "no-existe.txt"], capture_output=True).returncode, 1)

    def test_paths_are_relative_to_the_caller(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "pagina.html"), "w", encoding="utf-8") as f:
                f.write("<p>Vive en la Calle Olivo 10, Madrid</p>\n")
            with open(os.path.join(tmp, "limpia.html"), "w", encoding="utf-8") as f:
                f.write("<p>El juez cita a declarar al exministro</p>\n")
            run = subprocess.run([sys.executable, _SCRIPT, "--strict", "pagina.html"], capture_output=True, cwd=tmp)
            limpia = subprocess.run([sys.executable, _SCRIPT, "--strict", "limpia.html"], capture_output=True, cwd=tmp)
        self.assertEqual(run.returncode, 1)
        self.assertIn("[domicilio]", run.stdout.decode())
        self.assertEqual(limpia.returncode, 0)

    def test_by_line_does_not_join_two_lines(self):
        dos = "Población residente en 2025\nDatos del padrón\n"
        with tempfile.TemporaryDirectory() as tmp:
            ruta = os.path.join(tmp, "texto.txt")
            with open(ruta, "w", encoding="utf-8") as f:
                f.write(dos)
            juntas = subprocess.run([sys.executable, _SCRIPT, "--strict", ruta], capture_output=True).returncode
            separadas = subprocess.run([sys.executable, _SCRIPT, "--strict", "--by-line", ruta], capture_output=True).returncode
            with open(ruta, "w", encoding="utf-8") as f:
                f.write("Titular limpio\nVive en la Calle Olivo 10, Madrid\n")
            run = subprocess.run([sys.executable, _SCRIPT, "--strict", "--by-line", ruta], capture_output=True)
        self.assertEqual((juntas, separadas), (1, 0))
        self.assertEqual(run.returncode, 1)
        self.assertIn(":2  [domicilio]", run.stdout.decode())

    def test_the_approved_binary_passes_however_it_is_named(self):
        raiz = os.path.join(os.path.dirname(_SCRIPT), "..")
        run = subprocess.run([sys.executable, _SCRIPT, "app/opengraph-image.png"], capture_output=True, cwd=os.path.join(raiz, "web"))
        self.assertEqual(run.returncode, 0, run.stdout)

    def test_an_image_with_a_text_extension_fails(self):
        bmp = b"BM" + (30054).to_bytes(4, "little") + bytes(4) + (54).to_bytes(4, "little") + b"\xff" * 200
        png = b"\x89PNG\r\n\x1a\n" + b"x" * 200
        pgm = b"P5\n2 2\n255\n" + b"abcd"
        comentada = b"P5\n# una nota\n2 2\n255\n" + b"abcd"
        tar = _tar()
        for blob in (bmp, png, b"%PDF-1.7 texto", pgm, comentada, tar):
            with tempfile.TemporaryDirectory() as tmp:
                ruta = os.path.join(tmp, "anexo.txt")
                with open(ruta, "wb") as f:
                    f.write(blob)
                self.assertEqual(subprocess.run([sys.executable, _SCRIPT, ruta], capture_output=True).returncode, 1)

    def test_the_report_prints_no_text_of_the_line(self):
        # A document URL keeps its path out of the masking, so the line of a hit may still hold an identifier.
        linea = "https://example.org/doc/" + _j("oficina", "@", "ejemplo.test") + "/acta?v=" + _j("1234", "BCD") + "\n"
        salida = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            ruta = os.path.join(tmp, "texto.txt")
            with open(ruta, "w", encoding="utf-8") as f:
                f.write(linea)
            with contextlib.redirect_stdout(salida):
                self.assertEqual(scan.main(["--strict", ruta]), 1)
        self.assertIn("[matrícula]", salida.getvalue())
        for trozo in ("ejemplo.test", "example.org", "acta"):
            self.assertNotIn(trozo, salida.getvalue())

    def test_prose_that_looks_like_a_binary_header_is_still_text(self):
        prosa = "x" * 254 + " ajustar el plazo " + "y" * 300 + "\n"
        self.assertEqual(prosa[257:262], "ustar")
        for texto in ("P5 y P6 son dos grupos de trabajo.\n", prosa):
            self.assertEqual(self._run(texto), 0, texto[:20])

    def test_the_tar_header_check_is_what_rejects_a_tar(self):
        tar = _tar()
        self.assertTrue(scan._is_tar(tar))
        with tempfile.TemporaryDirectory() as tmp:
            ruta = os.path.join(tmp, "anexo.txt")
            with open(ruta, "wb") as f:
                f.write(tar)
            self.assertIsNone(scan.read_text(ruta)[0])
            with mock.patch.object(scan, "_is_tar", lambda blob: False):
                self.assertIsNotNone(scan.read_text(ruta)[0])

    def test_a_tracked_path_that_cannot_be_read_fails_the_tree_scan(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.symlink(os.path.join(tmp, "no-existe.md"), os.path.join(tmp, "enlace.md"))
            with mock.patch.object(scan, "ROOT", tmp), mock.patch.object(scan, "tracked_files", lambda root: ["enlace.md"]), \
                    contextlib.redirect_stdout(io.StringIO()):
                real = scan.scan_paths
                with mock.patch.object(scan, "scan_paths", lambda paths, root=tmp, **kw: real(paths, root=tmp, **kw)):
                    self.assertEqual(scan.main([]), 1)

    def test_an_address_does_not_hide_the_mailbox_on_the_next_line(self):
        correo = _j("contacto", "@", "correo.test")
        for calle in ("Calle Olivo 10",):
            hits = scan.scan_text("README.md", calle + "\nOficina " + correo + "\n")
            self.assertIn(("correo", 2), [(h.label, h.line) for h in hits if h.high], calle)
            self.assertEqual(self._run(calle + "\nOficina " + correo + "\n"), 1)
            self.assertEqual(self._run(calle + "\n"), 0)
            self.assertEqual(self._run(calle + "\n", "--strict"), 1)

    def test_the_report_of_a_mailbox_does_not_print_the_address_that_ends_on_its_line(self):
        correo = _j("contacto", "@", "correo.test")
        texto = "Domicilio: Calle\nOlivo 10, 2º B, Oficina " + correo + "\n"
        with tempfile.TemporaryDirectory() as tmp:
            ruta = os.path.join(tmp, "README.md")
            with open(ruta, "w", encoding="utf-8") as f:
                f.write(texto)
            run = subprocess.run([sys.executable, _SCRIPT, "--all", ruta], capture_output=True)
        salida = run.stdout.decode()
        self.assertEqual(run.returncode, 1)
        self.assertIn(":2  [correo]", salida)
        for trozo in ("Olivo 10", "2º B", correo):
            self.assertNotIn(trozo, salida)

    def test_the_report_masks_an_identifier_in_a_path(self):
        correo = _j("vecina", "@", "correo.test")
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, correo, "carpeta-" * 30))
            ruta = os.path.join(tmp, correo, "carpeta-" * 30, "anexo.txt")
            with open(ruta, "wb") as f:
                f.write(b"%PDF-1.7 texto")
            run = subprocess.run([sys.executable, _SCRIPT, ruta, os.path.join(tmp, correo, "no-existe.txt")], capture_output=True)
        self.assertEqual(run.returncode, 1)
        self.assertEqual(run.stdout.decode().count("<ruta con un identificador en el nombre; sha256 de la ruta "), 2)
        self.assertNotIn("anexo.txt", run.stdout.decode())
        self.assertNotIn(correo, run.stdout.decode())

    def test_the_report_names_no_identifier_from_a_path_or_an_extension(self):
        telefono, pegado, matricula = _j("699-12-", "34-56"), _j("6991", "23456"), _j("M-1234", "-AB")
        files = {f"recortes/tel-{telefono}.png": b"x", f"adjuntos/{matricula}.png": b"x", f"anexo.tel-{pegado}": b"texto\n"}
        with tempfile.TemporaryDirectory() as tmp:
            for name, blob in files.items():
                os.makedirs(os.path.dirname(os.path.join(tmp, name)) or tmp, exist_ok=True)
                with open(os.path.join(tmp, name), "wb") as f:
                    f.write(blob)
            salida = io.StringIO()
            real = scan.scan_paths
            with mock.patch.object(scan, "ROOT", tmp), mock.patch.object(scan, "tracked_files", lambda root: list(files)), \
                    mock.patch.object(scan, "scan_paths", lambda paths, root=tmp, **kw: real(paths, root=tmp, **kw)), \
                    contextlib.redirect_stdout(salida):
                self.assertEqual(scan.main([]), 1)
        self.assertEqual(salida.getvalue().count("BINARIO"), 3)
        for trozo in (telefono, pegado, matricula, "34-56", "1234"):
            self.assertNotIn(trozo, salida.getvalue())

    def test_a_link_to_the_approved_image_is_not_approved(self):
        blob = b"\x89PNG\r\n\x1a\n" + b"imagen aprobada" * 20
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "web", "app"))
            os.makedirs(os.path.join(tmp, "docs"))
            with open(os.path.join(tmp, "web", "app", "opengraph-image.png"), "wb") as f:
                f.write(blob)
            os.symlink(os.path.join(tmp, "web", "app", "opengraph-image.png"), os.path.join(tmp, "docs", "anexo.md"))
            real = scan.scan_paths
            def corre(files):
                with mock.patch.object(scan, "ROOT", tmp), mock.patch.object(scan, "tracked_files", lambda root: files), \
                        mock.patch.dict(scan.APPROVED_BINARIES, {"web/app/opengraph-image.png": scan.hashlib.sha256(blob).hexdigest()}), \
                        mock.patch.object(scan, "scan_paths", lambda paths, root=tmp, **kw: real(paths, root=tmp, **kw)), \
                        contextlib.redirect_stdout(io.StringIO()):
                    return scan.main([])
            self.assertEqual(corre(["web/app/opengraph-image.png"]), 0)
            self.assertEqual(corre(["web/app/opengraph-image.png", "docs/anexo.md"]), 1)

    def test_a_read_error_does_not_print_the_path(self):
        correo = _j("vecina", "@", "correo.test")
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, correo))
            for nombre in ("anexo.pdf", "notas.md"):
                with open(os.path.join(tmp, correo, nombre), "wb") as f:
                    f.write(b"texto\n")
            salida, errores = io.StringIO(), io.StringIO()
            real = scan.scan_paths

            def falla(*a, **k):
                raise PermissionError(13, "Permission denied", os.path.join(tmp, correo, "x"))
            with mock.patch.object(scan, "ROOT", tmp), mock.patch.object(scan, "tracked_files", lambda root: [f"{correo}/anexo.pdf", f"{correo}/notas.md"]), \
                    mock.patch.object(scan, "scan_paths", lambda paths, root=tmp, **kw: real(paths, root=tmp, **kw)), \
                    mock.patch.object(scan, "_sha256", falla), mock.patch.object(scan, "read_text", falla), \
                    contextlib.redirect_stdout(salida), contextlib.redirect_stderr(errores):
                self.assertEqual(scan.main([]), 1)
        self.assertIn("BINARIO", salida.getvalue())
        self.assertIn("ILEGIBLE", salida.getvalue())
        self.assertNotIn(correo, salida.getvalue() + errores.getvalue())

    def test_a_path_through_a_missing_directory_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "README.md"), "w", encoding="utf-8") as f:
                f.write("Texto limpio\n")
            self.assertEqual(subprocess.run([sys.executable, _SCRIPT, "--strict", "README.md"], capture_output=True, cwd=tmp).returncode, 0)
            run = subprocess.run([sys.executable, _SCRIPT, "--strict", "no-existe/../README.md"], capture_output=True, cwd=tmp)
        self.assertEqual(run.returncode, 1)

    def test_a_path_through_a_linked_directory_reads_what_the_caller_would_open(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "a", "real"))
            os.makedirs(os.path.join(tmp, "b"))
            os.symlink(os.path.join(tmp, "a", "real"), os.path.join(tmp, "b", "enlace"))
            with open(os.path.join(tmp, "a", "f.txt"), "w", encoding="utf-8") as f:
                f.write("Vive en la Calle Olivo 10, Madrid\n")
            with open(os.path.join(tmp, "b", "f.txt"), "w", encoding="utf-8") as f:
                f.write("Texto limpio\n")
            # b/enlace/../f.txt is a/f.txt for the system; collapsing the `..` by hand would read b/f.txt.
            run = subprocess.run([sys.executable, _SCRIPT, "--strict", "enlace/../f.txt"], capture_output=True, cwd=os.path.join(tmp, "b"))
        self.assertEqual(run.returncode, 1)
        self.assertIn("[domicilio]", run.stdout.decode())

    def test_a_mailbox_glued_to_a_street_hides_both(self):
        correo = _j("oficina", "@", "correo.test")
        with tempfile.TemporaryDirectory() as tmp:
            ruta = os.path.join(tmp, "README.md")
            with open(ruta, "w", encoding="utf-8") as f:
                f.write(correo + ".Calle Olivo 10, 2º B.\n")
            run = subprocess.run([sys.executable, _SCRIPT, "--all", ruta], capture_output=True)
        salida = run.stdout.decode()
        self.assertEqual(run.returncode, 1)
        self.assertIn("[correo]", salida)
        for trozo in ("Olivo", "2º B", "oficina"):
            self.assertNotIn(trozo, salida)

    def test_a_file_that_vanishes_before_it_is_read_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            ruta = os.path.join(tmp, "README.md")
            with open(ruta, "w", encoding="utf-8") as f:
                f.write("Texto limpio\n")
            real = scan.scan_paths

            def desaparece(paths, root=tmp, **kw):
                os.remove(ruta)  # there when `main` listed it, gone when it is read
                return real(paths, root=tmp, **kw)
            with mock.patch.object(scan, "ROOT", tmp), mock.patch.object(scan, "tracked_files", lambda root: ["README.md"]), \
                    mock.patch.object(scan, "scan_paths", desaparece), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(scan.main([]), 1)
