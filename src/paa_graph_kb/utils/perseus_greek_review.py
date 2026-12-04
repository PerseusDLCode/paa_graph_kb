"""
Build the review workbook for the Beta Code conversion (track-a/perseus-greek-unicode).

For the classicists who check the conversion (sent as a Google Sheet,
2026-12-04): a read-me, questions on the conventions, the random sample
from docs/perseus_greek_unicode.org (same seed), the repaired spans, the
possible encoder slips, and every converted span, each with its object,
field and surrounding text. Rebuild after changing the conversion:

    make perseus-greek-review PERSEUS_XML_DIR=/path/to/paa-xml/original

Needs openpyxl (dev dependency group).
"""

from __future__ import annotations

import argparse
import bisect
import html
import random
import re
from pathlib import Path
from typing import Any

from openpyxl import Workbook  # type: ignore[import-untyped]
from openpyxl.styles import Alignment, Font, PatternFill  # type: ignore[import-untyped]
from openpyxl.worksheet.datavalidation import DataValidation  # type: ignore[import-untyped]

from paa_graph_kb.utils.perseus_betacode import (
    GREEK_SPAN,
    collect,
    convert_greek_spans,
    psi_words,
    repair,
    to_unicode,
)
from paa_graph_kb.utils.perseus_entities import resolve_entities

SEED = 20261204  # as in perseus_betacode's report
SAMPLE = 50
CONTEXT = 90  # characters of context on each side

_FIELD = re.compile(r"<(\w+)>([^<]*)</\1>")
_RECORD = re.compile(r"<(artifact|img)>")

# (question, Beta Code example, Unicode example)
CONVENTIONS = [
    ("The Perseus entity &koppa; is read as archaic koppa Ϙ (U+03D8), not the numeral sign ϟ. "
     "All 11 occurrences are in capitals: Kroton coin legends and a horse's name on a vase.",
     "&koppa;*R*O", "ϘΡΟ"),
    ("The Perseus entity &epig-rough; is read as heta Ͱ (U+0370), the rough-breathing letter; "
     "the originals also type U+0370 directly for the same formula. 184 occurrences, most in vase "
     "inscriptions, some before lowercase letters.",
     "&epig-rough;e/ra", "Ͱέρα"),
    ("The Perseus entity &longs; (long s) is read as a medial sigma σ, so that a word-final "
     "sigma can be shown in its medial form. All 5 are in one note: \"[ſſ] for [tt], not [ſ] for [ſſ]\".",
     "&longs;&longs;", "σσ"),
    ("? after a letter is the Beta Code underdot (uncertain letter), combining dot below (U+0323).",
     "*L?", "Λ̣"),
    ("V is digamma: capital Ϝ after *, lowercase ϝ otherwise, also where a lowercase v stands "
     "among capitals.", "*M*A*N*E*Q*E*K*E *V*E*K*A*B*O*L*O*I", "ΜΑΝΕΘΕΚΕ ϜΕΚΑΒΟΛΟΙ"),
    ("Leiden brackets, braces and parentheses are kept as typed. A parenthesis right after a "
     "capital is read as a parenthesis (expansion), not a breathing.",
     "...*E*I*A *E*U*F*H*R*O(*U)", "...ΕΙΑ ΕΥΦΗΡΟ(Υ)"),
    ("Final sigma at a bracket: sigma is medial if a letter follows after the bracket, final "
     "if the word ends.", "ka[s]ka  /  *Dru/[as]", "κα[σ]κα  /  Δρύ[ας]"),
    ("Unescaped colon is the Beta Code high stop (ano teleia ·); a colon the encoders escaped "
     "(&colon;) stays a colon. Likewise escaped / | ( ) [ ] stay literal.",
     "E)/FUN:   /   *Q*R*O*F*O*S&colon;", "ἔφυν·   /   ΘΡΟΦΟΣ:"),
    ("Accents use the standard Unicode normalization (NFC), so an acute is stored as the tonos "
     "form (ά U+03AC), which is the same character in NFC.", "a)/ndra", "ἄνδρα"),
    ("! is left as typed. It occurs in runs inside capitals (35 times). What does it mark?",
     "*N*E!!!!*P", "ΝΕ!!!!Π"),
    ("{n_repaired} spans had encoder slips (a stray or misplaced *, a breathing before the *, a "
     "backtick for a grave) that were repaired automatically before conversion. Is that acceptable, "
     "or should they be left exactly as encoded? See the Repairs tab.",
     "*A*S* X*A*I", "ΑΣ ΧΑΙ"),
    ("{n_slips} spans have a lowercase letter inside a word in capitals, probably a letter typed "
     "without its *; they were left as encoded. Should they be corrected? See the Possible slips tab.",
     "C*R*U*S*H", "ξΡΥΣΗ"),
]


def plain(text: str) -> str:
    """Raw-XML field text as a reader sees it: entities resolved, markup dropped."""
    text = resolve_entities(text)  # entities in the raw XML
    text = html.unescape(text)  # the escaped P4 markup
    text = resolve_entities(text)  # entities inside the P4 markup
    text = re.sub(r"<lb\s*/?>", " / ", text, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    return " ".join(text.split())


def locate(xml_dir: Path) -> dict[tuple[str, int], dict[str, str]]:
    """
    Object id, object name, field and context for the k-th span of each file.

    Ids follow the converter's rule (aa_N across the *Artifact.xml files in
    file-name order); for image captions, the image number.
    """
    located = {}
    artifact_n = 0
    for path in sorted(xml_dir.glob("*.xml")):
        raw = path.read_text(encoding="utf-8")
        starts = [m.start() for m in _RECORD.finditer(raw)]
        ids, names = [], []
        for i, start in enumerate(starts):
            seg = raw[start : starts[i + 1] if i + 1 < len(starts) else len(raw)]
            if path.name.endswith("Artifact.xml"):
                artifact_n += 1
                ids.append(f"aa_{artifact_n}")
                m = re.search(r"<name>([^<]*)</name>", seg)
                names.append(plain(m.group(1)) if m else "")
            else:
                m = re.search(r"<archive_number>([^<]*)</archive_number>", seg)
                ids.append(m.group(1).strip().removeprefix("Perseus:image:").strip() if m else "")
                names.append("(image caption)")
        fields = [(m.start(2), m.end(2), m.group(1)) for m in _FIELD.finditer(raw)]
        field_starts = [f[0] for f in fields]
        for k, m in enumerate(GREEK_SPAN.finditer(raw)):
            fstart, fend, tag = fields[bisect.bisect_right(field_starts, m.start()) - 1]
            ri = bisect.bisect_right(starts, m.start()) - 1
            before = plain(convert_greek_spans(raw[fstart : m.start()]))
            after = plain(convert_greek_spans(raw[m.end() : fend]))
            if len(before) > CONTEXT:
                before = "… " + before[-CONTEXT:]
            if len(after) > CONTEXT:
                after = after[:CONTEXT] + " …"
            span = plain(to_unicode(m.group(1)))
            located[(path.name, k)] = {
                "id": ids[ri],
                "name": names[ri],
                "field": tag,
                "context": f"{before} ⟦{span}⟧ {after}".strip(),
            }
    return located


def rows(xml_dir: Path) -> list[dict[str, Any]]:
    """Every converted span, in perseus_betacode.collect order, with its location."""
    located = locate(xml_dir)
    counter: dict[str, int] = {}
    out = []
    for s in collect(xml_dir):
        k = counter.get(s.file, 0)
        counter[s.file] = k + 1
        out.append(
            {
                "span": s,
                **located[(s.file, k)],
                "beta": html.unescape(s.beta),  # <lb> shown as markup; entities stay visible
                "repaired": html.unescape(repair(s.beta)),
                "unicode": plain(s.greek),
            }
        )
    return out


# --- workbook -------------------------------------------------------------------

_FONT = "Arial"
_HEAD = Font(name=_FONT, bold=True, color="FFFFFF")
_HEAD_FILL = PatternFill("solid", fgColor="44546A")
_INPUT_FILL = PatternFill("solid", fgColor="FFF2CC")
_BODY = Font(name=_FONT, size=10)
_GREEK = Font(name=_FONT, size=12)
_WRAP = Alignment(wrap_text=True, vertical="top")

_SPAN_HEAD = ["#", "Object", "Object name", "Field", "Beta Code (as encoded)", "Unicode",
              "In context (⟦converted span⟧)"]
_SPAN_WIDTHS = [5, 11, 24, 16, 38, 34, 60]


def _table(ws: Any, headers: list[str], widths: list[int], data: list[list[Any]],
           inputs: tuple[int, ...] = (), greek: tuple[int, ...] = (), choices: str = "") -> None:
    """Header row, data, wrapped text; ``inputs`` columns yellow, first one a drop-down."""
    ws.append(headers)
    for c, w in enumerate(widths, start=1):
        cell = ws.cell(1, c)
        cell.font, cell.fill, cell.alignment = _HEAD, _HEAD_FILL, _WRAP
        ws.column_dimensions[cell.column_letter].width = w
    for r in data:
        ws.append(r)
    last = len(data) + 1
    for row in ws.iter_rows(min_row=2, max_row=last):
        for cell in row:
            cell.font = _GREEK if cell.column in greek else _BODY
            cell.alignment = _WRAP
            if cell.column in inputs:
                cell.fill = _INPUT_FILL
    if choices and inputs:
        dv = DataValidation(type="list", formula1=f'"{choices}"', allow_blank=True)
        ws.add_data_validation(dv)
        col = ws.cell(1, inputs[0]).column_letter
        dv.add(f"{col}2:{col}{last}")
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions


def _span_row(i: int, r: dict[str, Any], extra: tuple[str, ...] = ()) -> list[Any]:
    return [i, r["id"], r["name"], r["field"], r["beta"], *extra, r["unicode"], r["context"]]


def _psi_sheet(wb: Any, title: str, psi: list[tuple[dict[str, Any], str]]) -> None:
    _table(wb.create_sheet(title),
           ["#", "Object", "Object name", "Field", "Word with Ψ", "Beta Code (as encoded)",
            "In context (⟦converted span⟧)", "Psi or upsilon?", "Correction / comment"],
           [5, 11, 24, 16, 26, 38, 60, 14, 40],
           [[i, r["id"], r["name"], r["field"], w, r["beta"], r["context"], None, None]
            for i, (r, w) in enumerate(psi, start=1)],
           inputs=(8, 9), greek=(5,), choices="Psi,Upsilon,Other,Unsure")


def build_psi_only(all_rows: list[dict[str, Any]], out: Path) -> None:
    """Just the psi sheet, to add to a workbook already sent."""
    psi = [(r, w) for r in all_rows for w in psi_words(r["unicode"])]
    wb = Workbook()
    _psi_sheet(wb, f"Psi or upsilon ({len(psi)})", psi)
    wb.remove(wb.active)
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)
    print(f"✅ {out}: {len(psi)} words with psi")


def build(all_rows: list[dict[str, Any]], out: Path) -> None:
    sample = random.Random(SEED).sample(all_rows, min(SAMPLE, len(all_rows)))
    repaired = [r for r in all_rows if r["span"].repaired]
    slips = [r for r in all_rows if r["span"].mixed_case]
    psi = [(r, w) for r in all_rows for w in psi_words(r["unicode"])]
    conventions = [
        (q.format(n_repaired=len(repaired), n_slips=len(slips)), b, u) for q, b, u in CONVENTIONS
    ]
    tabs = {
        "conventions": "Conventions",
        "sample": f"Sample ({len(sample)})",
        "repairs": f"Repairs ({len(repaired)})",
        "slips": f"Possible slips ({len(slips)})",
        "psi": f"Psi or upsilon ({len(psi)})",
    }

    wb = Workbook()
    readme = wb.active
    readme.title = "Read me"

    _table(wb.create_sheet(tabs["conventions"]),
           ["#", "Question", "Example: Beta Code", "Example: Unicode", "Agree?", "Comment"],
           [5, 70, 30, 30, 12, 45],
           [[i, q, b, u, None, None] for i, (q, b, u) in enumerate(conventions, start=1)],
           inputs=(5, 6), greek=(4,), choices="Agree,Disagree,Unsure")
    _table(wb.create_sheet(tabs["sample"]),
           _SPAN_HEAD + ["Correct?", "Correction / comment"], _SPAN_WIDTHS + [12, 40],
           [_span_row(i, r) + [None, None] for i, r in enumerate(sample, start=1)],
           inputs=(8, 9), greek=(6,), choices="Correct,Wrong,Unsure")
    _table(wb.create_sheet(tabs["repairs"]),
           _SPAN_HEAD[:5] + ["Beta Code after repair"] + _SPAN_HEAD[5:]
           + ["Repair OK?", "Correction / comment"],
           _SPAN_WIDTHS[:5] + [38] + _SPAN_WIDTHS[5:] + [12, 40],
           [_span_row(i, r, (r["repaired"],)) + [None, None]
            for i, r in enumerate(repaired, start=1)],
           inputs=(9, 10), greek=(7,), choices="OK,Leave as encoded,Wrong,Unsure")
    _table(wb.create_sheet(tabs["slips"]),
           _SPAN_HEAD + ["What should it be?", "Comment"], _SPAN_WIDTHS + [30, 40],
           [_span_row(i, r) + [None, None] for i, r in enumerate(slips, start=1)],
           inputs=(8, 9), greek=(6,))
    _psi_sheet(wb, tabs["psi"], psi)
    _table(wb.create_sheet("All spans"),
           _SPAN_HEAD + ["Comment"], _SPAN_WIDTHS + [40],
           [_span_row(i, r) + [None] for i, r in enumerate(all_rows, start=1)],
           inputs=(8,), greek=(6,))

    readme.column_dimensions["A"].width = 26
    readme.column_dimensions["B"].width = 100
    lines: list[tuple[str | None, str | None]] = [
        ("Perseus Art & Archaeology: Greek converted from Beta Code to Unicode", None),
        (None, None),
        ("What this is",
         "The Greek in the Perseus A&A catalogue records (vase, coin, sculpture, building and site "
         f"records, and image captions) was encoded in Beta Code. We have converted all "
         f"{len(all_rows):,} Greek passages to Unicode for the new Perseus A&A knowledge base. The "
         "original XML is unchanged; the Unicode goes into the data the project works from."),
        ("What we ask",
         "Please check the conventions we chose and a sample of the results. Fill in the yellow "
         "columns only; the drop-downs offer the expected answers, and the comment columns are "
         "free text."),
        (None, None),
        (tabs["conventions"],
         f"{len(conventions)} questions about how particular marks and Perseus entities were "
         "read. Most important."),
        (tabs["sample"], f"{len(sample)} passages drawn at random. Is the Unicode right?"),
        (tabs["repairs"],
         "Passages with encoder slips that were corrected automatically before conversion."),
        (tabs["slips"],
         "Passages with a lowercase letter inside a word in capitals, left as encoded."),
        (tabs["psi"],
         "Every word with Ψ. In Beta Code Y is psi, but the encoders sometimes typed Y for "
         "upsilon (ΔΙΟΝΨΣΟΣ). Which is meant?"),
        ("All spans",
         "Every converted passage, for searching or for spotting problems we missed (use the "
         "filter)."),
        (None, None),
        ("Columns",
         "Object: the Perseus record id (aa_N), or the image number for captions. Beta Code: as "
         "typed in the original, with Perseus entities (&koppa;, &lpar;) as written. In context: "
         "the converted field around the passage, with the passage in ⟦ ⟧ and line breaks shown "
         "as /."),
        ("Example answer",
         "Possible slips row \"C*R*U*S*H\": What should it be? = ΧΡΥΣΗ; "
         "Comment = \"C typed for X; Chryse\"."),
        (None, None),
        ("Progress", None),
    ]
    for line in lines:
        readme.append(list(line))
    progress_row = readme.max_row
    for key, col, n in [("conventions", "E", len(conventions)), ("sample", "H", len(sample)),
                        ("repairs", "I", len(repaired)), ("slips", "H", len(slips)),
                        ("psi", "H", len(psi))]:
        name = tabs[key]
        readme.append([name, f"=COUNTA('{name}'!{col}2:{col}{n + 1})&\" of {n} answered\""])
    for row in readme.iter_rows():
        for cell in row:
            cell.font = Font(name=_FONT, size=10, bold=cell.column == 1)
            cell.alignment = _WRAP
    readme["A1"].font = Font(name=_FONT, size=14, bold=True)
    readme.merge_cells("A1:B1")
    readme.cell(progress_row, 1).font = Font(name=_FONT, size=11, bold=True)

    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)
    print(f"✅ {out}: {len(all_rows)} spans, sample {len(sample)}, "
          f"{len(repaired)} repaired, {len(slips)} possible slips")


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the Greek conversion review workbook")
    parser.add_argument("--xml-dir", type=Path, required=True,
                        help="original/ in a clone of PerseusDLCode/paa-xml")
    parser.add_argument("--out", type=Path, required=True, help="The .xlsx to write")
    parser.add_argument("--psi-only", action="store_true",
                        help="Write only the psi sheet (to add to a workbook already sent)")
    args = parser.parse_args()
    (build_psi_only if args.psi_only else build)(rows(args.xml_dir), args.out)


if __name__ == "__main__":
    main()
