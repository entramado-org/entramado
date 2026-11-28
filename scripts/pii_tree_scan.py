#!/usr/bin/env python3
"""PII pass over the WHOLE tracked tree, with the redaction rules of `scripts/redact.py`.

It runs those rules over every tracked text file — code, tests, docs, YAML — because the public tree
must not carry a DNI/NIE, phone, WhatsApp id, IBAN, IMEI or cadastral reference of a natural person
anywhere, fixtures included.

    python3 scripts/pii_tree_scan.py          # tracked tree; exit 1 on any high-severity hit
    python3 scripts/pii_tree_scan.py --all    # also list addresses and plates (manual review; --strict where nobody reviews)
    python3 scripts/pii_tree_scan.py FILE...  # only these files
    python3 scripts/pii_tree_scan.py --strict FILE...  # addresses and plates fail too
    python3 scripts/pii_tree_scan.py --strict --exceptions datos/excepciones.yaml FILE...  # …save approved headlines

High severity: DNI, NIE, IBAN, bank account (CCC), IMEI, phone / WhatsApp id, cadastral reference, personal e-mail
address. Low: street addresses and plates (company seats, court addresses and synthetic examples are frequent there;
reviewed by hand). The e-mail rule is this scan's own (the API serves no e-mail to mask) and also reads an address
spelled out ("usuario_ficticio arroba gmail punto com") or flattened into words ("usuario_ficticio gmail com"), the
way a generated key carries it. Written with an @, any domain counts except the project's own, the RFC example
domains and WhatsApp JIDs.
The serve-time rules only match compact, upper-case identifiers, so each line with enough digits is also
scanned, with the high-severity rules, in normalised variants: letters stuck to digits upper-cased
("12345678z", "es91…"), then dots, dashes or spaces of any width removed between digits, one kind of
separator per variant ("612-34-56-78", "612.345.678", an IBAN grouped with U+00A0). A hit that only a
variant finds must carry a valid check character (DNI/NIE letter, IBAN mod 97, IMEI Luhn): a variant
exists to catch a real identifier written in another format, not a number that happens to touch a letter.
Shapes that are never identifiers are skipped (hex hashes, the scheme, host and path of a URL — never its
query or fragment —, amounts with their currency, procurement file numbers, round prefixes) and the
synthetic fixtures of the redaction tests are allowlisted BY VALUE, never by file.
Every tracked file is read as text (UTF-8, UTF-16 with BOM, else Latin-1); a binary passes only if its path and
sha256 are in APPROVED_BINARIES, and a file that is not readable text fails the gate instead of being skipped. The report shows
the path, the line number and the label only, so a hit never copies an identifier into a CI log.
"""
from __future__ import annotations

import argparse
import codecs
import hashlib
import html
import json
import os
import re
import subprocess
import sys
from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass, field

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from redact import _PATTERNS, redact_text  # noqa: E402

HIGH = {"DNI", "NIE", "IBAN", "cuenta bancaria", "IMEI", "teléfono", "referencia catastral", "correo"}
_LABEL = re.compile(r"\[([^\]]+?) ocult[oa]\]")

# Synthetic values used by the tests (scripts/tests/test_redact.py, test_pii_tree_scan.py) and in comments (canonical
# fakes: 12345678Z, the official example IBAN, the Wikipedia IMEI, 612345678, usuario_ficticio@gmail.com — Gmail
# takes no underscore, so no mailbox has it...). Compared after dropping spaces, dots, dashes, the plus sign and the
# at and dot of an e-mail address, written or spelled out, so "+ 34 612 34 56 78" and "34612345678" are the same
# value, and so are every spelling of the fake address.
SYNTHETIC = {
    "12345678Z", "12345678A", "X1234567L", "ES9121000418450200051332", "21000418450200051332", "356938035643809", "35693803564380",
    "612345678", "34612345678", "0034612345678", "34623456789", "51912345678", "34634567890", "1612345678",
    "12345A001000010000AB", "1234567AB1234C0001DE", "1234567AB1234C", "0123456789",
    "USUARIO_FICTICIOGMAILCOM",
}
# Personal e-mail address: a mailbox of 4+ characters, then the provider and its domain, with an @, "(at)" or
# "arroba" between them (dots and "punto" optional), glued to the provider, or as loose words, the way the BOE
# recon sweep flattens a key ("usuario_ficticio gmail com"; a real one slipped through on 07-10-2026). Loose words
# never end in a bare dot: "una cuenta gmail.com" is prose, and a provider with no mailbox before it ("Gmail",
# "@gmail.com") is not an address.
_DOT_WORD = r"(?:[(\[]dot[)\]]|\bpunto\b)"
_DOT = rf"(?:\.|{_DOT_WORD})"
_PROVIDER = r"(?:gmail|hotmail|outlook|yahoo|protonmail|icloud)"
_MAIL = re.compile(
    r"(?<![A-Za-z0-9._-])[A-Za-z0-9][A-Za-z0-9._-]{2,}[A-Za-z0-9]"
    rf"(?:[ \t]*(?:@|[(\[]at[)\]]|\barroba\b)[ \t]*{_PROVIDER}[ \t]*(?:{_DOT}[ \t]*)?"
    rf"|{_PROVIDER}[ \t]*(?:{_DOT}[ \t]*)?"
    rf"|[ \t]+{_PROVIDER}(?:[ \t]+|[ \t]*{_DOT_WORD}[ \t]*))"
    r"(?:com|es|net)(?![A-Za-z0-9])", re.I)
# Any other address written with an @, whatever its domain (a mailbox of 4+ characters, like the rule above, a dotted host, a TLD): a
# personal address on a company or ISP domain is as identifying as one at a big provider. The project's own
# addresses, the RFC example domains and WhatsApp JIDs (phone numbers, caught above as such) are not mailboxes.
_MAIL_DOMAINS_OK = r"(?:entramado\.org|example\.(?:com|org|net|invalid)|s\.wha[lt]sapp\.net|g\.us)"
_MAIL_ANY = re.compile(
    r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]{4,}@"
    rf"(?!{_MAIL_DOMAINS_OK}(?![A-Za-z0-9-]))"
    r"(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}(?![A-Za-z0-9-])", re.I)
# Shapes the serve-time rules would mask in prose but that are not identifiers in a repo. Matched on the
# line as written; a hit inside one of them is skipped.
FALSE_POSITIVE = [
    re.compile(r"[0-9a-f]{32,}", re.I),                    # sha / hex ids (audit units, chunk ids)
    # Scheme, host and path of a URL (timestamps, article, BOE and CENDOJ ids). It ends at a quote, bracket
    # or angle bracket, so the markup around it is scanned, and so are its query and fragment.
    re.compile(r"https?://[^\s\"'<>()\[\]{}|\\^`?#]+", re.I),
    # Procurement file numbers, also slugged into entity ids: 2021/EA26/00001152E, LegalCase:2021-ea26-00001152e.
    re.compile(r"\b\d{4}(?:/[A-Z]+\d*/|-[A-Z]+\d+-)\d{8}[A-Z]\b", re.I),
    re.compile(r"\b20\d{6}-[A-Z]\b", re.I),                # audit round prefixes: 20260906-L
    # Dates and the ids built on them: 2021-06-18, run 20260622-153012, case 2023-11-20-004321-1.
    re.compile(r"\b(?:19|20)\d{2}-?[01]\d-?[0-3]\d(?:[-T]\d+)*\b"),
    re.compile(r"\bsize = \d+"),                           # artifact sizes in uv.lock: size = 654321098
    # Amounts with their currency: 600.000.000 €, 699 000 000 de euros, $699.000.000,50.
    re.compile(r"(?:[€$]|\b(?:eur|usd)\b)\s?\d{1,3}(?:[.\s]\d{3})+(?:,\d+)?"
               r"|\b\d{1,3}(?:[.\s]\d{3})+(?:,\d+)?\s?(?:de\s)?(?:[€$]|(?:euros?|eur|usd|d[oó]lares)\b)", re.I),
]
# Binary formats, never read as text: each needs its approval (APPROVED_BINARIES) or it fails.
BINARY_EXT = {".pdf", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".woff", ".woff2", ".ttf", ".tgz", ".gz",
              ".zip", ".sqlite", ".pyc"}


@dataclass(frozen=True)
class _Rule:
    rx: re.Pattern[str]
    label: str
    placeholder: str  # what the API serves in place of the match
    keeps_cue: bool   # the replacement starts with \1: the locative cue before an address stays visible


def _rule(rx: re.Pattern[str], repl: str) -> _Rule:
    label = _LABEL.search(repl)
    return _Rule(rx, label.group(1) if label else repl, repl.removeprefix("\\1"), repl.startswith("\\1"))


_MAIL_RULES = [_rule(_MAIL, "[correo oculto]"), _rule(_MAIL_ANY, "[correo oculto]")]
RULES = [_rule(rx, repl) for rx, repl in _PATTERNS] + _MAIL_RULES
# Addresses and mailboxes are also looked for apart from each other. In one ordered pass whichever runs first can
# eat what the other needs: an address swallows the words after its number ("oficina …", across a line break)
# and with them the start of a mailbox; a mailbox swallows a "Calle" glued to its domain. So the mail rules run
# a second time over the text the address rules have not touched yet, and the two sets of matches are joined.
_ADDRESS_FROM = next(i for i, (_, repl) in enumerate(_PATTERNS) if "[domicilio oculto]" in repl)
_BEFORE_ADDRESSES = [_rule(rx, repl) for rx, repl in _PATTERNS[:_ADDRESS_FROM]]
_HIGH_RULES = [r for r in RULES if r.label in HIGH]

# Letters stuck to a digit, directly or across one dot or dash: "12345678z", "x-1234567-l", "es91…".
_CASE = re.compile(r"(?<=\d)[-.]?[A-Za-z]+|[A-Za-z]+(?=[-.]?\d)")
# One variant per kind of separator, so a pair of coordinates or a date next to a number do not merge. Dots
# and dashes also join an isolated NIE prefix or trailing control letter ("X.1234567.L"); a letter after a
# space is prose ("612 34 56 78 Y …") and the API already accepts a plain space before a control letter.
_JOINS = [re.compile(rf"(?<=\d){s}(?=\d)|(?<=(?<![A-Z0-9])[XYZ]){s}(?=\d)|(?<=\d){s}(?=[A-Z](?![A-Z0-9]))")
          for s in (r"\.", r"[-\u2010\u2011]")]
_JOINS.append(re.compile(r"(?<=\d)[ \t\u00a0\u2000-\u200a\u202f\u205f\u3000](?=\d)"))
# No identifier is grouped like a date, and a collapsed date next to a letter reads as a DNI ("01-09-2025 p.12").
_DATE = re.compile(r"(?<!\d)(?:\d{1,2}([-./])\d{1,2}\1(?:19|20)\d{2}|(?:19|20)\d{2}([-./])\d{1,2}\2\d{1,2})(?!\d)")
_DIGITS = str.maketrans("", "", "0123456789")
_FILL = "\0"  # stands for an identifier already masked: no word character, digit or space, like "[DNI oculto]"
_NOT_NEWLINE = re.compile(r"[^\n]")
_DNI_LETTERS = "TRWAGMYFPDXBNJZSQVHLCKE"
_CONTROLS = dict.fromkeys([*range(0x00, 0x09), *range(0x0E, 0x20), 0x7F])


@dataclass
class Hit:
    path: str
    line: int
    label: str
    masked: str  # the line as the API would serve it (identifier replaced by its placeholder)
    start: int = -1  # columns of the match in its line; `end` is past the line when the match runs on below
    end: int = -1

    @property
    def high(self) -> bool:
        return self.label in HIGH


@dataclass
class TreeScan:
    hits: list[Hit] = field(default_factory=list)
    analysed: Counter = field(default_factory=Counter)   # encoding -> files read
    skipped: Counter = field(default_factory=Counter)    # binary extension, or "no existe" -> files
    unreadable: list[tuple[str, str]] = field(default_factory=list)  # (path, why): these fail the gate
    binaries: list[str] = field(default_factory=list)  # binary files nobody approved: these fail the gate
    missing: list[str] = field(default_factory=list)  # listed, but not there when read: these fail the gate


def _normalise(value: str) -> str:
    return re.sub(r"[\s.+\-@]|[(\[](?:at|dot)[)\]]|\b(?:arroba|punto)\b", "", value, flags=re.I)


def _check_ok(label: str, value: str) -> bool:
    """Whether the check character of a normalised identifier is right; labels without one pass."""
    if label == "DNI":
        return _DNI_LETTERS[int(value[:8]) % 23] == value[8]
    if label == "NIE":
        return _DNI_LETTERS[int(str("XYZ".index(value[0])) + value[1:8]) % 23] == value[8]
    if label == "IBAN":
        return int(value[4:] + str(int(value[0], 36)) + str(int(value[1], 36)) + value[2:4]) % 97 == 1
    if label == "IMEI" and len(value) == 15:
        digits = [int(d) for d in value]
        return (sum(digits[-1::-2]) + sum(sum(divmod(2 * d, 10)) for d in digits[-2::-2])) % 10 == 0
    return True


def _matches(rules: list[_Rule], text: str) -> list[tuple[_Rule, int, int, str]]:
    """(rule, start, end, matched text) in the order `redact_text` masks them: each rule runs over what the
    previous ones left. A match is blanked with filler of its own length (newlines kept), so offsets stay
    those of `text` and a later rule cannot match a masked identifier again."""
    found = []
    for rule in rules:
        spans = [(m.end(1) if rule.keeps_cue else m.start(), m.end()) for m in rule.rx.finditer(text)]
        for start, end in spans:
            found.append((rule, start, end, text[start:end]))
            text = text[:start] + _NOT_NEWLINE.sub(_FILL, text[start:end]) + text[end:]
    return found


def _variants(line: str) -> list[tuple[str, list[int]]]:
    """The normalised forms of `line` that differ from it, each with the index in `line` of its characters."""
    cased = _CASE.sub(lambda m: m.group(0).upper(), line)
    out = [(cased, list(range(len(line))))] if cased != line else []
    dates = {i for m in _DATE.finditer(cased) for i in range(*m.span())}
    for join in _JOINS:
        dropped = {m.start() for m in join.finditer(cased)} - dates
        if dropped:
            keep = [i for i in range(len(cased)) if i not in dropped]
            out.append(("".join(cased[i] for i in keep), keep))
    return out


def _masked(line: str, spans: list[tuple[int, int, str]]) -> str:
    out, pos = [], 0
    for start, end, placeholder in sorted(spans):
        if end > pos:
            out += [line[pos:max(start, pos)], placeholder]
            pos = end
    out.append(line[pos:])
    return redact_text("".join(out)).strip()[:160]


def scan_text(path: str, text: str, every: bool = False) -> list[Hit]:
    """Apply the serve-time rules in order (as `redact_text` does) to the text as written and the high-severity
    ones to the normalised variants of each line; keep every match that is neither a known false-positive
    shape nor a synthetic fixture (nor, when only a variant finds it, a wrong check character). A value repeated
    in a line counts once, unless `every`: then each match is a hit with its own columns."""
    lines = text.split("\n")
    starts = [0]
    for line in lines[:-1]:
        starts.append(starts[-1] + len(line) + 1)
    found: dict[int, list[tuple[int, int, _Rule, str, bool]]] = {}  # line -> (start, end, rule, raw, as written)
    tails: dict[int, list[tuple[int, int, str]]] = {}  # line -> (start, end, placeholder) of a match begun above
    runs_on: set[tuple[int, int]] = set()  # (line, start) of a match that continues on the next line
    ordered = _matches(RULES, text)
    seen = {(start, end) for _, start, end, _ in ordered}
    apart = [m for m in _matches(_BEFORE_ADDRESSES + _MAIL_RULES, text)[:]
             if any(m[0] is r for r in _MAIL_RULES) and (m[1], m[2]) not in seen]
    for rule, start, end, raw in ordered + apart:
        i = bisect_right(starts, start) - 1
        found.setdefault(i, []).append((start - starts[i], min(end - starts[i], len(lines[i])), rule, raw, True))
        if end - starts[i] > len(lines[i]):
            runs_on.add((i, start - starts[i]))
        # A match that runs over a line break counts once, on its first line, but stays masked on the others:
        # the report of another hit there must not print the rest of it.
        j = i + 1
        while j < len(lines) and starts[j] < end:
            tails.setdefault(j, []).append((0, min(end - starts[j], len(lines[j])), rule.placeholder))
            j += 1
    for i, line in enumerate(lines):
        if len(line) - len(line.translate(_DIGITS)) < 7:  # every high-severity identifier has 7+ digits
            continue
        for variant, index in _variants(line):
            for rule, start, end, raw in _matches(_HIGH_RULES, variant):
                found.setdefault(i, []).append((index[start], index[end - 1] + 1, rule, raw, False))
    hits = []
    for i, matches in sorted(found.items()):
        fp_spans = [m.span() for fp in FALSE_POSITIVE for m in fp.finditer(lines[i])]
        labels: dict[tuple, tuple[str, int, int]] = {}
        spans = list(tails.get(i, []))
        for start, end, rule, raw, as_written in matches:
            value = _normalise(raw).upper()
            if value in SYNTHETIC or any(a <= start and end <= b for a, b in fp_spans):
                continue
            # Masked in the report even when it does not count (repeated, or a wrong check character).
            spans.append((start, end, rule.placeholder))
            key = (rule.label, value, start) if every else (rule.label, value)
            if key not in labels and (as_written or _check_ok(rule.label, value)):
                labels[key] = (rule.label, start, end + ((i, start) in runs_on))
        if labels:
            masked = _masked(lines[i], spans)
            hits.extend(Hit(path, i + 1, label, masked, start, end) for label, start, end in labels.values())
    return hits


def _is_tar(blob: bytes) -> bool:
    header = blob[:512]
    if len(header) < 512 or header[257:262] != b"ustar":
        return False
    try:
        declared = int(header[148:156].strip(b" \x00") or b"x", 8)
    except ValueError:
        return False
    return declared == sum(header[:148]) + 8 * 32 + sum(header[156:])


# How an image, a PDF or an archive starts, whatever its extension says.
_MAGIC = (b"\x89PNG", b"%PDF", b"GIF8", b"\xff\xd8\xff", b"PK\x03\x04", b"RIFF", b"\x1f\x8b", b"II*\x00", b"MM\x00*", b"BM",
          b"\x00\x00\x01\x00", b"wOF", b"\xd0\xcf\x11\xe0")


def _safe(path: str) -> str:
    """A path as the report may print it: a file name can carry an identifier too. Each component is read on its
    own and as running text (separators as spaces), with every rule and variant; if anything matches, the report
    names the file by a digest of its path instead."""
    parts = [c for c in re.split(r"[/\\]", path) if c]
    probe = "\n".join(parts + [re.sub(r"[-_.]+", " ", c) for c in parts])
    if scan_text("", probe):
        return f"<ruta con un identificador en el nombre; sha256 de la ruta {hashlib.sha256(path.encode('utf-8', 'surrogateescape')).hexdigest()[:12]}>"
    return path


def read_text(path: str) -> tuple[str | None, str]:
    """(text, encoding) of a file, or (None, why) when its bytes are not text the rules can read."""
    with open(path, "rb") as f:
        blob = f.read()
    # Binary Netpbm: magic, then width and height (and the maximum value) as figures. TAR: a header whose checksum
    # field holds the sum of its 512 bytes. Prose that merely starts with "P5 " or carries "ustar" is still text.
    # (a `#` comment may sit between the header fields)
    gap = rb"(?:\s|#[^\r\n]*[\r\n])+"
    netpbm = re.match(rb"P[456]" + gap + rb"\d+" + gap + rb"\d+(?:\s|#)", blob) is not None
    if _is_tar(blob) or netpbm or (
            blob.startswith(_MAGIC) and (not blob.startswith(b"BM") or blob[6:10] == b"\x00\x00\x00\x00")):
        return None, "empieza como un formato binario (imagen, PDF o archivo comprimido)"
    if blob.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        try:
            text, encoding = blob.decode("utf-16"), "utf-16"
        except UnicodeDecodeError:
            return None, "BOM UTF-16 con bytes inválidos"
    else:
        try:
            text, encoding = blob.decode("utf-8-sig"), "utf-8"
        except UnicodeDecodeError:
            text, encoding = blob.decode("latin-1"), "latin-1"
    # UTF-16/32 without BOM or binary data: NULs and control bytes would split every identifier.
    controls = len(text) - len(text.translate(_CONTROLS))
    if controls * 20 > len(text):
        return None, f"{controls} caracteres de control en {len(text)}: ¿UTF-16/32 sin BOM o binario?"
    return text, encoding


def tracked_files(root: str) -> list[str]:
    out = subprocess.run(["git", "-C", root, "ls-files", "-z"], check=True, capture_output=True).stdout
    return [p for p in out.decode("utf-8", "surrogateescape").split("\0") if p]


# The rules cannot read a binary file, so the tree carries only the ones approved here, by path AND content.
# Everything else must be one of the text formats of this repository: an image under another extension (a .bmp,
# a scan with no extension) is not read as Latin-1 and waved through.
TEXT_EXT = {".py", ".sh", ".ts", ".tsx", ".mjs", ".css", ".html", ".md", ".txt", ".yaml", ".yml", ".json",
            ".jsonc", ".svg"}
TEXT_NAMES = {".gitignore", "CODEOWNERS", "LICENSE", "LICENSE-DATA", "_headers"}
APPROVED_BINARIES = {
    "web/app/opengraph-image.png": "87339eee09ff15984cabf5415a0006c4385550c9e580caf77930e558cfe42bf6",
}


def _sha256(path: str) -> str:
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


_ELEMENT = [(">", "<")]  # the whole text of an element
# A whole JSON string VALUE, written once or inside another string: the quote follows a `:`, `,` or `[` and a
# `,`, `}` or `]` follows the closing one. Quotes around a phrase inside a longer text do not look like that.
_STRING = [(o + q, q + c) for q in ('"', '\\"') for o in ":,[" for c in ",}]"]


def _forms(text: str) -> dict[str, list[tuple[str, str]]]:
    """An approved headline as the built site may write it — as is or HTML-escaped in an element, and inside one
    or two JSON strings (with the characters the hydration script of Next.js writes as \\uXXXX, before or after
    the outer string) — each with what must stand right before and right after it for it to be the whole value."""
    def next_js(s: str) -> str:
        return s.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")

    def inner(s: str) -> str:
        return json.dumps(s, ensure_ascii=False)[1:-1]

    # (React's Flight format writes a string that starts with `$` as `$$…`)
    once = inner("$" + text if text.startswith("$") else text)
    forms: dict[str, list[tuple[str, str]]] = {}
    for form in (text, html.escape(text), html.escape(text, quote=False)):
        forms.setdefault(form, []).extend(_ELEMENT)
    for form in {once, inner(text)} | {f for o in (once, inner(text)) for f in (next_js(o), inner(o), inner(next_js(o)), next_js(inner(o)))}:
        forms.setdefault(form, []).extend(_STRING)
    return forms


def _yaml(path: str):
    """The YAML of `path`; a syntax error names the place only (PyYAML quotes the line, which may be a headline)."""
    import yaml  # only the options that read data need it; the tree scan stays on the standard library

    try:
        with open(path, encoding="utf-8") as handle:
            return yaml.safe_load(handle)
    except Exception as error:  # noqa: BLE001 - a scalar that fails to convert raises ValueError with its text
        mark = getattr(error, "problem_mark", None)
        where = f", línea {mark.line + 1}, columna {mark.column + 1}" if mark else ""
        raise SystemExit(f"{_safe(path)}: YAML no válido{where}") from None


def load_exceptions(path: str) -> list[str]:
    """The headlines whose address/plate hits the owner approved one by one (`datos/excepciones.yaml`). Each must
    still need its exception, and exactly that one: the labels it lists are the low-severity labels the headline
    raises on its own, and it raises no high-severity one. Messages name the entry by position, never its text."""
    data = _yaml(path)
    if not isinstance(data, dict) or set(data) != {"excepciones"} or not isinstance(data["excepciones"], list):
        raise SystemExit(f"{_safe(path)}: se espera un único bloque «excepciones:» con una lista")
    titles = []
    for n, row in enumerate(data["excepciones"]):
        if not isinstance(row, dict) or set(row) != {"titulo", "etiquetas"} or not isinstance(row["titulo"], str) \
                or "\n" in row["titulo"] or not isinstance(row["etiquetas"], list) \
                or not all(isinstance(e, str) for e in row["etiquetas"]):
            raise SystemExit(f"{_safe(path)}: excepciones[{n}] lleva «titulo» (una línea de texto) y «etiquetas» (lista)")
        hits = scan_text("", row["titulo"])
        raised = sorted({h.label for h in hits if not h.high})
        if any(h.high for h in hits) or not raised or sorted(row["etiquetas"]) != raised:
            raise SystemExit(f"{_safe(path)}: excepciones[{n}] no vale: el titular debe dar solo hallazgos de baja severidad "
                             f"y «etiquetas» debe ser exactamente {raised}")
        titles.append(row["titulo"])
    return titles


@dataclass
class _Approved:
    hits: set[tuple[str, int, int]]  # what the form raises when it stands alone: (label, start, end)
    around: list[tuple[str, str]]  # what must stand right before and after it (unused when it is a whole line)


def _approved(forms: dict[str, list[tuple[str, str]]]) -> dict[str, _Approved]:
    return {form: _Approved({(h.label, h.start, h.end) for h in scan_text("", form, every=True) if not h.high}, around)
            for form, around in forms.items()}


def _with_exceptions(rel: str, text: str, approved: dict[str, _Approved], whole: bool = False) -> list[Hit]:
    """Hits of `text` without the low-severity ones an approved headline raises by itself. A hit is dropped only
    when it is one of those — same label, same columns inside the headline — and the headline is the whole line
    (`whole`: a field of the data, a block of a page) or the whole text of an element or of a JSON string. A
    second address beside it, a longer one (another street number, a floor, a string that goes on after an
    escape), one that starts before it or runs on below, a different label and every high-severity hit still count.

    Known limits. (1) The raw files are matched by what stands right around the headline, not by parsing them: page
    code that quoted an approved headline inside a longer JSON text in a `<script>` (JSON-LD, a description) could
    get the exception there, and the visible-text dump does not read scripts. The site has no such text; if one is
    ever derived from headlines, it needs its own scan. Nothing in `datos/` can reach this. (2) A headline whose
    hit comes from a rule that runs to the next full stop («reside en 12 apartamentos…») cannot be approved: in
    the built file the match goes on into the markup, the columns differ and the hit stays. It fails closed."""
    if not approved:
        return scan_text(rel, text)
    hits = scan_text(rel, text, every=True)
    if all(h.high for h in hits):
        return hits
    lines = text.split("\n")
    kept = []
    for h in hits:
        line = lines[h.line - 1]
        if whole:
            places = [(0, line)] if line in approved else []
        else:
            places = [(m.start(), form) for form, a in approved.items() for m in re.finditer(re.escape(form), line)
                      if any(line[:m.start()].endswith(before) and line.startswith(after, m.end()) for before, after in a.around)]
        if h.high or not any((h.label, h.start - at, h.end - at) in approved[form].hits for at, form in places):
            kept.append(h)
    return kept


def scan_paths(paths: list[str], root: str = ROOT, closed: bool = False, by_line: bool = False,
               exceptions: list[str] | None = None, whole: bool = False, titles: list[bool] | None = None) -> TreeScan:
    """`closed` is the whole-tree mode: a file is an approved binary or a known text format, or it fails."""
    result = TreeScan()
    # A field of the data is the headline as written; the built site may escape it.
    forms: dict[str, list[tuple[str, str]]] = {}
    for title in exceptions or []:
        for form, around in ({title: []} if whole else _forms(title)).items():
            forms.setdefault(form, []).extend(around)
    headlines = _approved(forms)
    for rel in paths:
        ext = os.path.splitext(rel)[1].lower()
        full = os.path.join(root, rel)
        # The approval is by the path inside the repository, however the caller named the file.
        # …and only for a regular file under that very path: a link to the approved image is not the image.
        approved = None if os.path.islink(full) else APPROVED_BINARIES.get(
            os.path.relpath(os.path.abspath(full), os.path.abspath(root)).replace(os.sep, "/"))
        is_text = ext in TEXT_EXT or os.path.basename(rel) in TEXT_NAMES
        if ext in BINARY_EXT or approved or (closed and not is_text):
            # A fixed label for anything else: an unknown extension is free text and goes to the summary line.
            result.skipped[ext if ext in BINARY_EXT else "otro formato"] += 1
            # A file nobody approved is rejected without opening it, and a failed read never carries its own
            # message (it names the path) to the report.
            try:
                ok = approved is not None and os.path.isfile(full) and approved == _sha256(full)
            except OSError:
                ok = False
            if not ok:
                result.binaries.append(rel)
        elif not os.path.isfile(full):
            result.skipped["no existe"] += 1
            result.missing.append(rel)
        else:
            try:
                text, how = read_text(full)
            except OSError as e:
                text, how = None, f"no se pudo leer ({type(e).__name__})"
            if text is None:
                result.unreadable.append((rel, how))
            else:
                result.analysed[how] += 1
                if by_line and titles is not None and len(text.splitlines()) != len(titles):
                    # Counted on the very text that is scanned: an empty or cut dump does not pass.
                    result.unreadable.append((rel, "no tiene una línea por cada entrada de su mapa de orígenes"))
                elif by_line:
                    # Each line is a text of its own (a field, a block of a page): no rule joins two of them.
                    for n, line in enumerate(text.splitlines(), 1):
                        # In a dump of the data, only the `titulo` of a feed item may be an approved headline.
                        ok = headlines if titles is None or titles[n - 1] else {}
                        result.hits.extend(Hit(h.path, n, h.label, h.masked) for h in _with_exceptions(rel, line, ok, whole))
                else:
                    result.hits.extend(_with_exceptions(rel, text, headlines, whole and by_line))
    return result


_TITLE = re.compile(r"(?:.*/)?feed\.yaml: items › \d+ › titulo")
# What the extractors write: `página <ruta>` or `<ruta>: colección › posición › campo`, with the collections and
# fields of the data schema and nothing else.
_ORIGIN = re.compile(r"página ([\w./+-]+)|([\w./+-]+): (?:items|documentos) › \d{1,5} › "
                     r"(?:iso|titulo|medio|url|fecha|organismo|designacion)")


def _counts(counter: Counter) -> str:
    return ", ".join(f"{key} {n}" for key, n in counter.most_common()) or "ninguno"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="PII scan of the tracked tree with the API redaction rules")
    ap.add_argument("paths", nargs="*", help="files to scan (default: every tracked file)")
    ap.add_argument("--all", action="store_true", help="also print low-severity hits (addresses, plates)")
    ap.add_argument("--strict", action="store_true",
                    help="low-severity hits fail too: for the text the site shows, where nobody reviews them by hand")
    ap.add_argument("--by-line", action="store_true",
                    help="every line is scanned on its own: for dumps that put one field or one block per line")
    ap.add_argument("--exceptions", metavar="YAML",
                    help="headlines whose address/plate hits are approved (datos/excepciones.yaml)")
    ap.add_argument("--origins", metavar="FILE",
                    help="with --by-line and one file: line N of FILE says where line N of the dump comes from, "
                         "and the report prints that instead of the dump's path and line")
    ap.add_argument("--whole-line", action="store_true",
                    help="with --by-line and --exceptions: an exception counts only when the line IS the headline "
                         "(a field of the data), not when the headline is part of it")
    args = ap.parse_args(argv)
    if args.whole_line and not (args.by_line and args.exceptions and args.origins):
        ap.error("--whole-line needs --by-line, --exceptions and --origins")
    if args.by_line and not args.paths:
        ap.error("--by-line needs the dumps to scan")
    origins = None
    if args.origins:
        if not args.by_line or len(args.paths) != 1:
            ap.error("--origins needs --by-line and exactly one file")
        if not os.path.isfile(args.paths[0]) or os.path.samefile(args.origins, args.paths[0]):
            print("pii-tree-scan: --origins no puede ser el propio volcado")
            return 1
        with open(args.origins, encoding="utf-8") as handle:
            origins = handle.read().splitlines()
        # One place per line of the dump (counted when the dump is read), each of the shape the extractors write
        # (a file, then keys and positions) and with a path the report may print. An empty map means the
        # extractor read nothing.
        shaped = [_ORIGIN.fullmatch(o) for o in origins]
        if not origins or not all(m and _safe(m.group(1) or m.group(2)) == (m.group(1) or m.group(2)) for m in shaped):
            print("pii-tree-scan: --origins no es el mapa de un volcado con al menos una línea")
            return 1
    exceptions = load_exceptions(args.exceptions) if args.exceptions else None
    # Files named on the command line are relative to where the caller stands, and every one must exist: a gate
    # that scans nothing must not pass.
    # (joined to the caller's directory as written: normalising `x/../f` would scan a file the caller cannot open)
    paths = [os.path.join(os.getcwd(), p) for p in args.paths] or tracked_files(ROOT)
    result = scan_paths(paths, closed=not args.paths, by_line=args.by_line, exceptions=exceptions, whole=args.whole_line,
                        titles=[bool(_TITLE.fullmatch(o) or o.startswith("página ")) for o in origins] if origins else None)
    # A tracked path that cannot be read (deleted, or a link whose target is gone) fails as well: whether a file
    # is there is decided once, when it is read.
    for path in result.missing:
        print(f"NO EXISTE  {_safe(path)}")
    if args.by_line and sum(result.analysed.values()) != len(paths):
        # A dump that was not read as text (a binary, even an approved one) was not checked at all.
        print("pii-tree-scan: con --by-line cada volcado tiene que leerse como texto")
        return 1
    high = [h for h in result.hits if h.high]
    low = [h for h in result.hits if not h.high]
    for path, why in result.unreadable:
        print(f"ILEGIBLE  {_safe(path)}  ({why}): si es texto, pásalo a UTF-8; un binario deliberado necesita su ruta y "
              "su sha256 en APPROVED_BINARIES")
    for path in result.binaries:
        print(f"BINARIO  {_safe(path)}: no es un formato de texto conocido ni un binario aprobado (APPROVED_BINARIES: ruta y sha256)")
    # Path, line and label only: the rest of the line may hold an identifier that no rule masks there.
    def where(h: Hit) -> str:
        return origins[h.line - 1] if origins else f"{_safe(h.path)}:{h.line}"

    for h in high:
        print(f"ALTO  {where(h)}  [{h.label}]")
    if args.all or args.strict:
        for h in low:
            print(f"bajo  {where(h)}  [{h.label}]")
    if args.strict and low:
        print("pii-tree-scan: un domicilio o una matrícula no se publica. Si es un titular literal y el hallazgo es "
              "falso, el dueño lo aprueba en datos/excepciones.yaml (titulo exacto + etiquetas)")
    print(f"pii-tree-scan: {len(paths)} ficheros: {sum(result.analysed.values())} analizados "
          f"({_counts(result.analysed)}), {sum(result.skipped.values())} saltados ({_counts(result.skipped)}), "
          f"{len(result.unreadable)} ilegibles; {len(high)} hallazgos de alta severidad, {len(low)} de baja "
          f"(domicilios/matrículas{'' if args.all else ', --all para verlos'})")
    return 1 if high or result.unreadable or result.binaries or result.missing or (args.strict and low) else 0


if __name__ == "__main__":
    sys.exit(main())
