"""
Convert the Beta Code Greek in the original Perseus A&A XML to Unicode.

Greek in the originals is Beta Code inside escaped P4 markup,
``&lt;foreign lang=&quot;Greek&quot;&gt;...&lt;/foreign&gt;`` (element and
``lang`` in any case, quoted or not, ``lang=gr`` once). This module
converts those spans in the raw XML, *before* named entities are resolved
(docs/forum.org, track-a/perseus-greek-unicode): the encoders escaped
literal punctuation inside Greek (``&lpar;`` ``&rpar;`` ``&sol;`` ...),
and once resolved those characters would read as Beta Code diacritics.

Conversion uses the Perseids ``beta-code`` package's table, wrapped so that:

- entity references and escaped tags (``&lt;lb&gt;``) pass through
  unchanged, so ``&koppa;``, ``&longs;``, ``&epig-rough;`` still become
  U+03D8, U+03C3, U+0370 and are never turned into final sigma;
- epigraphic marks that are not diacritics pass through: a ``( ) / \\ = | +``
  is a diacritic only after ``*`` or after a lowercase letter (a capital's
  diacritics come between ``*`` and the letter), and ``?`` (underdot)
  only after a letter -- so ``*O(*U)`` and a spaced ``|`` stay literal;
- digamma (``v``) and underdot (``?``), missing from the table, are added;
- final sigma is decided here: sigma is medial when the next character,
  skipping brackets, hyphens, literal parentheses and combining marks, is
  a Greek letter (``ka[s]ka``), final otherwise (``lo/go[s]``);
- a few encoder slips with stray ``*`` (``*A* T``, ``**``, ``*[S]``) and
  misplaced diacritics are repaired first; ``REPAIRS`` lists them all.

Output is NFC. Converted spans get a normalized ``<foreign lang="Greek">``.
"""

from __future__ import annotations

import argparse
import html
import random
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from beta_code import beta_code_to_greek  # type: ignore[import-untyped]

from paa_graph_kb.utils.perseus_entities import resolve_entities

GREEK_SPAN = re.compile(
    r"&lt;foreign\s+lang\s*=\s*(?:&quot;)*\s*(?:greek|gr)\s*(?:&quot;)*\s*&gt;"
    r"([^<]*?)&lt;/foreign\s*&gt;",
    re.IGNORECASE,
)
OPEN_TAG = "&lt;foreign lang=&quot;Greek&quot;&gt;"
CLOSE_TAG = "&lt;/foreign&gt;"

# Entity references (one or two levels) and escaped P4 tags: never Beta Code.
_TOKEN = re.compile(r"&lt;.*?&gt;|&(?:amp;)?#?[\w.-]+;")
# Escaped brackets are output as the brackets themselves, so the
# final-sigma rule can see them.
_BRACKETS = {"&lsqb;": "[", "&rsqb;": "]"}
# Escaped parentheses are literal, like unattached ( ) in the text.
_LITERAL_ENTITIES = {"&lpar;", "&rpar;"}
_MARKS = "()/\\=|+?"
_PUA = 0xE000

EXTRA_MAP = {
    "?": "̣",  # underdot (uncertain letter)
    "v": "ϝ",  # digamma
    "V": "ϝ",
    "*v": "Ϝ",
    "*V": "Ϝ",
}

# Encoder slips, repaired before conversion (each listed in the report).
REPAIRS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\*+ (?=[A-Za-z])"), " *"),  # "*A* T" -> "*A *T"
    (re.compile(r"\*\[\*?"), "[*"),  # "*[S]", "*[*O" -> "[*S]", "[*O"
    (re.compile(r"\*\](?=[A-Za-z])"), "]*"),  # "[*N*I*]K" -> "[*N*I]*K"
    (re.compile(r"\*{2,}"), "*"),  # "**" -> "*"
    (re.compile(r"(?:(?<=\s)|^)([()/\\=+]+)\*(?=[A-Za-z])"), r"*\1"),  # ")*A" -> "*)A"
    (re.compile(r"\*(?=&|[\]\s,.;:]|$)"), ""),  # stray "*" before entity, ], space, end
    (re.compile(r"(?<=[A-Za-z])`"), "\\\\"),  # backtick for grave accent
]


def repair(beta: str) -> str:
    """Apply REPAIRS to one span's Beta Code."""
    for pattern, replacement in REPAIRS:
        beta = pattern.sub(replacement, beta)
    return beta


def _is_greek_letter(ch: str) -> bool:
    return ch.isalpha() and ("Ͱ" <= ch <= "Ͽ" or "ἀ" <= ch <= "῿")


def to_unicode(beta: str) -> str:
    """Convert one Greek span's content (raw XML, entities unresolved)."""
    saved: list[str] = []
    transparent: set[str] = set("[]{}-")

    def protect(text: str, literal: bool = False) -> str:
        ch = chr(_PUA + len(saved))
        saved.append(text)
        if literal:
            transparent.add(ch)
        return ch

    def token(m: re.Match[str]) -> str:
        t = m.group(0)
        return _BRACKETS.get(t) or protect(t, literal=t in _LITERAL_ENTITIES)

    text = _TOKEN.sub(token, repair(beta))

    # Marks not attached to a letter are literal punctuation.
    out = []
    for i, c in enumerate(text):
        if c in _MARKS:
            j = i - 1
            while j >= 0 and text[j] in _MARKS:
                j -= 1
            prev = text[j] if j >= 0 else ""
            before = text[j - 1] if j >= 1 else ""
            letter = prev.isascii() and prev.isalpha()
            attached = letter if c == "?" else prev == "*" or (letter and before != "*")
            if not attached:
                out.append(protect(c, literal=True))
                continue
        out.append(c)

    chars = list(unicodedata.normalize("NFC", beta_code_to_greek("".join(out), EXTRA_MAP)))
    for i, c in enumerate(chars):
        if c in "σς":
            j = i + 1
            while j < len(chars) and (chars[j] in transparent or unicodedata.combining(chars[j])):
                j += 1
            chars[i] = "σ" if j < len(chars) and _is_greek_letter(chars[j]) else "ς"
    greek = unicodedata.normalize("NFC", "".join(chars))
    return re.sub(r"[-]", lambda m: saved[ord(m.group(0)) - _PUA], greek)


def final_text(greek: str) -> str:
    """
    A converted span as the JSON holds it: entities in the raw XML resolved,
    the escaped P4 markup unescaped (as parsing does), then the entities
    inside that markup resolved.
    """
    return resolve_entities(html.unescape(resolve_entities(greek)))


def psi_words(text: str, width: int = 12) -> list[str]:
    """
    The words with psi in a span, for checking Y typed for upsilon.

    Inscriptions without word division are cut to ``width`` characters
    either side of the psi.
    """
    words = []
    for word in text.split():
        for m in re.finditer("[Ψψ]", word):
            start, end = max(0, m.start() - width), m.end() + width
            words.append(("…" if start else "") + word[start:end] + ("…" if end < len(word) else ""))
    return words


def convert_greek_spans(raw: str) -> str:
    """Convert every Greek span in a raw Perseus XML document."""
    return GREEK_SPAN.sub(lambda m: OPEN_TAG + to_unicode(m.group(1)) + CLOSE_TAG, raw)


# --- report -----------------------------------------------------------------


@dataclass
class Span:
    file: str
    beta: str
    greek: str

    @property
    def text(self) -> str:
        """The converted span as the JSON holds it."""
        return final_text(self.greek)

    @property
    def repaired(self) -> bool:
        return repair(self.beta) != self.beta

    @property
    def leftover(self) -> bool:
        """ASCII letters or * left outside entities and escaped tags."""
        return bool(re.search(r"[A-Za-z*`]", _TOKEN.sub("", self.greek)))

    @property
    def mixed_case(self) -> bool:
        """A lowercase Greek letter right before a capital: an encoder slip?"""
        g = unicodedata.normalize("NFD", self.greek)
        g = "".join(c for c in g if not unicodedata.combining(c))
        return any(
            _is_greek_letter(a) and a.islower() and _is_greek_letter(b) and b.isupper()
            for a, b in zip(g, g[1:])
        )


def collect(xml_dir: Path) -> list[Span]:
    spans = []
    for path in sorted(xml_dir.glob("*.xml")):
        raw = path.read_text(encoding="utf-8")
        for m in GREEK_SPAN.finditer(raw):
            spans.append(Span(path.name, m.group(1), to_unicode(m.group(1))))
    return spans


def report(spans: list[Span], sample: int, seed: int) -> str:
    def row(s: Span) -> str:
        cell = lambda t: t.replace("|", "\\vert{}")  # noqa: E731
        return f"| {s.file} | ={cell(s.beta)}= | {cell(s.text)} |"

    by_file: dict[str, int] = {}
    for s in spans:
        by_file[s.file] = by_file.get(s.file, 0) + 1
    lines = [f"Spans converted: {len(spans)}", ""]
    lines += [f"- {f}: {n}" for f, n in by_file.items()]
    for title, chosen in (
        ("Spans with ASCII letters or * left", [s for s in spans if s.leftover]),
        ("Spans repaired before conversion", [s for s in spans if s.repaired]),
        ("Lowercase letter before a capital (not changed)", [s for s in spans if s.mixed_case]),
        ("Random sample", random.Random(seed).sample(spans, min(sample, len(spans)))),
    ):
        lines += ["", f"* {title} ({len(chosen)})", "", "| file | Beta Code | Unicode |", "|-"]
        lines += [row(s) for s in chosen]
    psi = [(s, w) for s in spans for w in psi_words(s.text)]
    lines += ["", f"* Psi or upsilon? ({len({id(s) for s, _ in psi})} spans, {len(psi)} occurrences)", "",
              "Y is psi in Beta Code, but the encoders sometimes typed Y for upsilon.", "",
              "| file | word | Beta Code |", "|-"]
    lines += [f"| {s.file} | {w} | ={s.beta.replace('|', chr(92) + 'vert{}')}= |" for s, w in psi]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Report on the Beta Code conversion")
    parser.add_argument("--xml-dir", type=Path, required=True)
    parser.add_argument("--sample", type=int, default=50)
    parser.add_argument("--seed", type=int, default=20261204)
    args = parser.parse_args()
    print(report(collect(args.xml_dir), args.sample, args.seed), end="")


if __name__ == "__main__":
    main()
