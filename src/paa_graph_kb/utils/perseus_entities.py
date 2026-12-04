"""
Resolve the named character entities in the original Perseus A&A XML.

The originals (``paa-xml/original/``) declare their entities only through
the Perseus P4 DTD, which no longer resolves; parsers that skip undefined
entities silently drop the characters (the old JSON's loss; see
docs/forum.org, track-a/perseus-json-encoding). This module resolves them
without the DTD: the HTML5 named-entity table, plus the few Perseus
entities it lacks. The five XML built-ins are left alone, so the result
is still well-formed XML (and P4 field markup stays markup). Any other
entity is an error.
"""

from __future__ import annotations

import re
from html.entities import html5

XML_BUILTINS = frozenset({"amp", "lt", "gt", "quot", "apos"})

# Perseus entities missing from HTML5 (code points confirmed in Claude
# Chat's Review, 2026-12-04; see docs/forum.org).
PERSEUS_EXTRA = {
    # GREEK LETTER ARCHAIC KOPPA: every occurrence is in Greek capitals
    # (coin legends, a vase inscription), the Q-shaped epigraphic letter.
    "koppa": "\u03d8",
    # GREEK SMALL LETTER SIGMA: the encoders used long s to force medial
    # sigma at the end of a word ("[ss] for [tt]"). Inserted as Unicode so
    # a later Beta Code conversion cannot apply the final-sigma rule.
    "longs": "\u03c3",
    # GREEK CAPITAL LETTER HETA: the originals also write this
    # inscription formula with &#x370; directly.
    "epig-rough": "Ͱ",
}

_ENTITY = re.compile(r"&([A-Za-z][A-Za-z0-9._-]*);")


class UnknownEntityError(ValueError):
    """A named entity that is neither an XML built-in nor in the table."""


def entity_value(name: str) -> str | None:
    """The replacement text for entity ``name``, or None if unknown."""
    if name in PERSEUS_EXTRA:
        return PERSEUS_EXTRA[name]
    return html5.get(name + ";")


def resolve_entities(text: str, where: str = "", as_refs: bool = False) -> str:
    """
    Replace every named entity except the XML built-ins with its character.

    With ``as_refs``, write numeric character references instead: for raw
    XML before parsing, where a reference can never be mistaken for markup.
    ``where`` (a file or record name) goes into the error message. Raises
    UnknownEntityError on an entity not in the table.
    """

    def sub(m: re.Match[str]) -> str:
        name = m.group(1)
        if name in XML_BUILTINS:
            return m.group(0)
        value = entity_value(name)
        if value is None:
            raise UnknownEntityError(f"unknown entity &{name}; in {where or 'input'}")
        if as_refs:
            return "".join(f"&#x{ord(ch):X};" for ch in value)
        return value

    return _ENTITY.sub(sub, text)
