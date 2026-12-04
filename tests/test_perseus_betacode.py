"""Tests for the Beta Code conversion of Greek in the Perseus XML.

Inputs are real spans from paa_xml/original (raw XML, entities not yet
resolved) unless marked otherwise.
"""

import unicodedata

import pytest

from paa_graph_kb.utils.perseus_betacode import (
    convert_greek_spans,
    final_text,
    psi_words,
    repair,
    to_unicode,
)
from paa_graph_kb.utils.perseus_entities import resolve_entities


def greek(beta: str) -> str:
    """Convert, then resolve entities as the converter does."""
    return resolve_entities(to_unicode(beta))


@pytest.mark.parametrize(
    ("beta", "expected"),
    [
        # escaped punctuation stays punctuation
        ("lu/xn&lpar;oi&rpar;", "λύχν(οι)"),
        # the source has epsilon and no breathing here
        ("&lsqb;*Eu&rsqb;rusqe/nes", "[Ευ]ρυσθένες"),
        ("*O*M*O*N*O*I &sol; *A", "ΟΜΟΝΟΙ / Α"),
        ("*H*D*U*L*O*S *F*I*L*O*K*L*E*O*S &verbar; *P*R*O*S*P*A*L*T*I*O*S",
         "ΗΔΥΛΟΣ ΦΙΛΟΚΛΕΟΣ | ΠΡΟΣΠΑΛΤΙΟΣ"),
        ("*Q*R*O*F*O*S&colon;", "ΘΡΟΦΟΣ:"),
        # all-capitals inscription
        ("*R*O*N*B*O*S *A*N*E*Q*E*K*E*N", "ΡΟΝΒΟΣ ΑΝΕΘΕΚΕΝ"),
        # accented lowercase quotation
        ("SU/GGONOS A)MFOTE/RWN TW=NDE *)AGE/LAOS E)/FUN:",
         "σύγγονος ἀμφοτέρων τῶνδε Ἀγέλαος ἔφυν·"),
        ("*Ptw|o/dwros", "Πτῳόδωρος"),
        # Perseus entities pass through; long s stays medial sigma
        ("&longs;&longs;", "σσ"),
        ("&koppa;*R*O", "ϘΡΟ"),
        ("&epig-rough;e/ra", "Ͱέρα"),
        # Leiden parentheses after capitals are not breathings
        ("...*E*I*A *E*U*F*H*R*O(*U)", "...ΕΙΑ ΕΥΦΗΡΟ(Υ)"),
        # final sigma: brackets inside a word, at the end of one
        ("*Acio[p]ei[qhs] ka[l]os", "Αξιο[π]ει[θης] κα[λ]ος"),
        ("*Dru/[as]", "Δρύ[ας]"),
        # underdot, digamma
        ("*L?", "Λ̣"),
        ("*M*A*N*E*Q*E*K*E *V*E*K*A*B*O*L*O*I", "ΜΑΝΕΘΕΚΕ ϜΕΚΑΒΟΛΟΙ"),
        # escaped line breaks stay markup
        ("*E*U*Q*H&lt;lb&gt;*N*I*A", "ΕΥΘΗ&lt;lb&gt;ΝΙΑ"),
    ],
)
def test_real_spans(beta: str, expected: str) -> None:
    assert greek(beta) == expected


def test_spaced_vertical_bar_is_a_divider() -> None:
    # Constructed (the forum Research's example): no span has one.
    assert greek("*S | *P*R*O*S") == "Σ | ΠΡΟΣ"


@pytest.mark.parametrize(
    ("beta", "repaired"),
    [
        ("*A*S* X*A*I", "*A*S *X*A*I"),
        ("*K*I*O*[S]", "*K*I*O[*S]"),
        ("[*N*I*]K*O*S", "[*N*I]*K*O*S"),
        ("*I*M**U*L*O*U", "*I*M*U*L*O*U"),
        ("*K*A*L*I*&koppa;*O", "*K*A*L*I&koppa;*O"),
        (")*Attikh=s", "*)Attikh=s"),
        ("skafai` e)n", "skafai\\ e)n"),
    ],
)
def test_repairs(beta: str, repaired: str) -> None:
    assert repair(beta) == repaired


def test_output_is_nfc() -> None:
    out = greek("OI(/DE ME A)QLOFO/ROU")
    assert out == "οἵδε με ἀθλοφόρου"
    assert unicodedata.is_normalized("NFC", out)


def test_spans_found_in_any_spelling_and_tag_normalized() -> None:
    raw = (
        "<f>&lt;Foreign lang=Greek&gt;*E*N&lt;/Foreign&gt; and "
        "&lt;foreign lang = &quot;Greek&quot;&gt;lo/gos&lt;/foreign&gt; and "
        "&lt;foreign lang=&quot;Latin&quot;&gt;lo/gos&lt;/foreign&gt;</f>"
    )
    assert convert_greek_spans(raw) == (
        "<f>&lt;foreign lang=&quot;Greek&quot;&gt;ΕΝ&lt;/foreign&gt; and "
        "&lt;foreign lang=&quot;Greek&quot;&gt;λόγος&lt;/foreign&gt; and "
        "&lt;foreign lang=&quot;Latin&quot;&gt;lo/gos&lt;/foreign&gt;</f>"
    )


def test_span_never_crosses_a_real_element() -> None:
    raw = "<a>&lt;foreign lang=Greek&gt;*E*N</a><b>x&lt;/foreign&gt;</b>"
    assert convert_greek_spans(raw) == raw


def test_final_text_is_what_the_json_holds() -> None:
    # The report showed ΚΑΛΙ&koppa;ΟΜΕ before this (Claude Chat's Review, finding 2a).
    assert final_text(to_unicode("*K*A*L*I*&koppa;*O*M*E[...]")) == "ΚΑΛΙϘΟΜΕ[...]"
    assert final_text(to_unicode("*E*U*Q*H&lt;lb&gt;*N*I*A")) == "ΕΥΘΗ<lb>ΝΙΑ"


def test_psi_words() -> None:
    assert psi_words("ΔΙΟΝΨΣΟΣ ΚΑΙ χέρνιψ") == ["ΔΙΟΝΨΣΟΣ", "χέρνιψ"]
    # unbroken inscriptions are cut around each psi
    assert psi_words("ΑΓΑΘΟΚΛΕΙΑΝΘΨΓΑΤΕΡΑΔΑΜΑΤΡΙ", width=3) == ["…ΑΝΘΨΓΑΤ…"]
