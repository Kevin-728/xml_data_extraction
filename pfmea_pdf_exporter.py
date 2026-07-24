"""
pfmea_pdf_exporter.py
─────────────────────
Exports the full PFMEA table from an MSR-FMEA XML file to a PDF document.

Layout
──────
  • Landscape A3, one wide table spanning the full page width.
  • One station-header row per process station showing station name,
    process function, and all characteristics (name → value).
  • One data row per leaf-cause fault with every XML field rendered.

  Columns (left → right)
  ──────────────────────
  NO. | Component/Process | Function | Failure Mode | C |
  Failure Effects | Failure Cause |
  Failure Prevention | Failure Detection |
  S | O | D | AP | Actions

  Failure Effects  →  "S: X  /  >> effect text  /  [annotation]"
  Failure Cause    →  "[actor]  /  ‹cause function›  /  >> cause  /  [note]"
  Prevention/Det.  →  one action per line + "[state]" on sub-line

Usage
─────
  python pfmea_pdf_exporter.py                      uses default XML
  python pfmea_pdf_exporter.py -o out.pdf           custom output path
  python pfmea_pdf_exporter.py --xml Other.xml -o out.pdf
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A3, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    BaseDocTemplate,
    Frame,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)

# ── Font registration ─────────────────────────────────────────────────────────

_FONT_DIR = Path("/usr/share/fonts/truetype/dejavu")


def _register_fonts() -> str:
    """Register DejaVu Sans; fall back to built-in Helvetica."""
    try:
        pdfmetrics.registerFont(TTFont("DV",      str(_FONT_DIR / "DejaVuSans.ttf")))
        pdfmetrics.registerFont(TTFont("DV-Bold", str(_FONT_DIR / "DejaVuSans-Bold.ttf")))
        pdfmetrics.registerFont(TTFont("DV-Obl",  str(_FONT_DIR / "DejaVuSans-Oblique.ttf")))
        return "DV"
    except Exception:
        return "Helvetica"


def _oblique(font: str) -> str:
    return "Helvetica-Oblique" if font == "Helvetica" else font + "-Obl"

def _bold(font: str) -> str:
    return "Helvetica-Bold" if font == "Helvetica" else font + "-Bold"


# ── CJK stripping ─────────────────────────────────────────────────────────────

_CJK_RE = re.compile(
    r"[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef\u3040-\u309f\u30a0-\u30ff]+"
)


def _en(text: str) -> str:
    """Strip CJK characters (and everything after the first CJK run) then
    clean up any trailing pipes / whitespace.
    Returns a clean English-only string."""
    if not text:
        return ""
    # Replace the first CJK block (and all subsequent content) with a marker
    result = _CJK_RE.sub("\uffff", text)
    result = result.split("\uffff")[0]
    # Strip trailing whitespace and lone pipe chars
    return result.rstrip(" |").strip()


def _esc(text: str) -> str:
    """Escape ReportLab XML metacharacters."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _para(text: str, style: ParagraphStyle) -> Paragraph:
    """English-only Paragraph."""
    return Paragraph(_esc(_en(text)), style)


def _para_raw(text: str, style: ParagraphStyle) -> Paragraph:
    """Paragraph from already-composed English text (no further stripping)."""
    return Paragraph(_esc(text), style)


# ── Colour palette ────────────────────────────────────────────────────────────

C_HDR_BG      = colors.HexColor("#1F3864")   # dark navy   – column headers
C_HDR_TEXT    = colors.white
C_STATION_BG  = colors.HexColor("#D6E4F0")   # steel blue  – station header rows
C_STATION_ACC = colors.HexColor("#2E75B6")   # rule line above station rows
C_ALT_ROW     = colors.HexColor("#F4F7FC")   # very light  – alternating rows
C_GRID        = colors.HexColor("#B0B8C8")
C_NOTE        = colors.HexColor("#555555")
C_STATE       = colors.HexColor("#777777")
C_ACTOR       = colors.HexColor("#1F3864")   # actor label colour
C_S_BOLD      = colors.HexColor("#C00000")   # S: value emphasis


# ── Paragraph styles ──────────────────────────────────────────────────────────

def _make_styles(font: str) -> dict[str, ParagraphStyle]:
    b = _bold(font)

    def S(name, fn=None, fs=6.5, ld=8.5, al=0, tc=colors.black):
        return ParagraphStyle(
            name, fontName=fn or font, fontSize=fs, leading=ld,
            wordWrap="LTR", spaceAfter=0, spaceBefore=0,
            alignment=al, textColor=tc,
        )

    return {
        "cell":      S("cell"),
        "cell_b":    S("cell_b",   fn=b),
        "col_hdr":   S("col_hdr",  fn=b,   al=1, tc=C_HDR_TEXT),
        "no":        S("no",       fs=6.0, ld=7.5),
        "station":   S("station",  fn=b,   fs=7.5, ld=10.0),
        "func_sub":  S("func_sub", fs=6.0, ld=8.0, tc=colors.HexColor("#333333")),
        "char_line": S("char_line",fs=6.0, ld=8.0, tc=colors.HexColor("#333333")),
        "note":      S("note",     fs=6.0, ld=7.5, tc=C_NOTE),
        "state":     S("state",    fs=5.5, ld=7.0, tc=C_STATE),
        "actor":     S("actor",    fn=b,             fs=6.0, ld=8.0, tc=C_ACTOR),
        "cause_fn":  S("cause_fn", fn=_oblique(font), fs=6.0, ld=8.0, tc=colors.HexColor("#444444")),
        "s_val":     S("s_val",    fn=b,   fs=6.0, ld=8.0, tc=C_S_BOLD),
    }


# ── Column widths (A3 landscape, 8 mm margins → 404 mm usable) ───────────────
#
#  Fixed:  NO(22) C(5) S(7) O(7) D(7) AP(7) Actions(18)  = 73 mm
#  Flex:   404 - 73 = 331 mm across 7 text columns
#          Component(1.2) Function(1.8) FailMode(1.5)
#          Effects(2.0) Cause(2.5) Prevention(2.5) Detection(2.0) = 13.5 units
#          1 unit ≈ 24.5 mm

_RAW_MM = [22, 29, 44, 37, 5, 49, 61, 61, 49, 7, 7, 7, 7, 18]
_MARGIN  = 8 * mm


def _col_widths(page_w: float) -> list[float]:
    usable = page_w - 2 * _MARGIN
    scale  = usable / (sum(_RAW_MM) * mm)
    return [w * mm * scale for w in _RAW_MM]


# ── Column header row ─────────────────────────────────────────────────────────

_COL_LABELS = [
    "NO.", "COMPONENT\nOR PROCESS", "FUNCTION",
    "FAILURE\nMODE", "C",
    "FAILURE\nEFFECTS", "FAILURE\nCAUSE",
    "FAILURE\nPREVENTION", "FAILURE\nDETECTION",
    "S", "O", "D", "AP", "ACTIONS\nR:/D:",
]


def _col_header_row(styles: dict) -> list:
    return [Paragraph(lbl, styles["col_hdr"]) for lbl in _COL_LABELS]


# ── Station header row ────────────────────────────────────────────────────────

def _station_row(station_name: str, func_name: str,
                 chars: list, styles: dict) -> list:
    """
    14-cell row.
    • Cols 0-3 (span): station name + process function sub-line
    • Cols 4-13 (span): characteristics listed as  name → value
    """
    s = styles

    # Left block
    left = [Paragraph(_esc(_en(station_name)), s["station"])]
    fn = _en(func_name)
    if fn:
        left.append(Paragraph(_esc(fn), s["func_sub"]))

    # Right block – characteristics
    right: list[Paragraph] = []
    for ch in chars:
        name = _en(ch.name)
        val  = _en(ch.value or "")
        if name:
            line = name + ("  →  " + val if val else "")
            right.append(Paragraph(_esc(line), s["char_line"]))

    return (
        [left]
        + ["", "", ""]                                          # span cols 1-3
        + [right or [Paragraph("", s["cell"])]]                 # col 4, span to 13
        + [""] * 9                                              # span cols 5-13
    )


# ── Cell builders ─────────────────────────────────────────────────────────────

def _effects_cell(row, styles: dict) -> list[Paragraph]:
    s = styles
    items: list[Paragraph] = []
    s_val = row.s or "—"
    items.append(_para_raw(f"S: {s_val}", s["s_val"]))
    eff = _en(row.failure_effects)
    if eff:
        items.append(_para_raw(f"\u00bb\u00bb {eff}", s["cell"]))
    ann = _en(row.effect_annotation)
    if ann:
        items.append(_para_raw(ann, s["note"]))
    return items or [_para_raw("—", s["cell"])]


def _cause_cell(row, styles: dict) -> list[Paragraph]:
    s = styles
    items: list[Paragraph] = []
    actor = _en(row.actor)
    if actor:
        items.append(_para_raw(f"[{actor}]", s["actor"]))
    cf = _en(row.cause_function)
    if cf:
        items.append(_para_raw(f"({cf})", s["cause_fn"]))
    cause = _en(row.failure_cause)
    if cause:
        items.append(_para_raw(f"\u00bb\u00bb {cause}", s["cell"]))
    ann = _en(row.fault_annotation)
    if ann:
        items.append(_para_raw(ann, s["note"]))
    return items or [_para_raw("—", s["cell"])]


def _action_cell(actions: list, styles: dict) -> list[Paragraph]:
    s = styles
    if not actions:
        return [_para_raw("—", s["cell"])]
    items: list[Paragraph] = []
    for a in actions:
        name = _en(a.name)
        if name:
            items.append(_para_raw(name, s["cell"]))
        if a.state:
            items.append(_para_raw(f"[{a.state}]", s["state"]))
    return items or [_para_raw("—", s["cell"])]


def _actions_rd_cell(actions_rd: list, styles: dict) -> list[Paragraph]:
    """Build the Actions R:/D: column cell.

    For each action that has a responsible person or due date, renders:
        action name
        R: Person Name
        D: M/D/YYYY  (completed on M/D/YYYY)   ← 'completed on' appended if present
    """
    s = styles
    if not actions_rd:
        return [_para_raw("", s["cell"])]
    items: list[Paragraph] = []
    for a in actions_rd:
        name = _en(a.name)
        if name:
            items.append(_para_raw(name, s["cell"]))
        if a.responsible:
            items.append(_para_raw(f"R: {a.responsible}", s["note"]))
        if a.due_date:
            d_line = f"D: {a.due_date}"
            if a.completed:
                d_line += f" (completed on {a.completed})"
            items.append(_para_raw(d_line, s["note"]))
    return items or [_para_raw("", s["cell"])]


def _data_row(row, styles: dict) -> list:
    s = styles
    return [
        _para_raw(row.no or "", s["no"]),
        _para(row.component_or_process, s["cell"]),
        _para(row.function, s["cell"]),
        _para(row.failure_mode, s["cell"]),
        _para(row.c, s["cell"]),
        _effects_cell(row, s),
        _cause_cell(row, s),
        _action_cell(row.prevention_actions, s),
        _action_cell(row.detection_actions, s),
        _para_raw(row.s  or "—", s["cell"]),
        _para_raw(row.o  or "—", s["cell"]),
        _para_raw(row.d  or "—", s["cell"]),
        _para_raw(row.ap or "—", s["cell"]),
        _actions_rd_cell(row.actions_rd, s),
    ]


# ── TableStyle helpers ────────────────────────────────────────────────────────

_PAD = 2.5


def _base_style() -> list:
    return [
        ("GRID",          (0, 0), (-1, -1), 0.3,  C_GRID),
        ("VALIGN",        (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING",   (0, 0), (-1, -1), _PAD),
        ("RIGHTPADDING",  (0, 0), (-1, -1), _PAD),
        ("TOPPADDING",    (0, 0), (-1, -1), _PAD),
        ("BOTTOMPADDING", (0, 0), (-1, -1), _PAD),
        # Column header row
        ("BACKGROUND",    (0, 0), (-1, 0),  C_HDR_BG),
        ("VALIGN",        (0, 0), (-1, 0),  "MIDDLE"),
        ("ROWBACKGROUND", (0, 0), (-1, 0),  C_HDR_BG),
        # Risk columns centred
        ("ALIGN",         (9, 1), (12, -1), "CENTER"),
        ("ALIGN",         (9, 0), (12,  0), "CENTER"),
    ]


def _station_style(ri: int) -> list:
    return [
        ("BACKGROUND",   (0, ri), (-1, ri), C_STATION_BG),
        ("SPAN",         (0, ri), (3,  ri)),
        ("SPAN",         (4, ri), (13, ri)),
        ("LINEABOVE",    (0, ri), (-1, ri), 1.5, C_STATION_ACC),
        ("LINEBELOW",    (0, ri), (-1, ri), 0.8, C_STATION_ACC),
        ("VALIGN",       (0, ri), (-1, ri), "TOP"),
        ("TOPPADDING",   (0, ri), (-1, ri), 4),
        ("BOTTOMPADDING",(0, ri), (-1, ri), 4),
    ]


def _alt_row_style(ri: int) -> list:
    return [("BACKGROUND", (0, ri), (-1, ri), C_ALT_ROW)]


# ── Table builder ─────────────────────────────────────────────────────────────

def _collect_rows(engine) -> list:
    """Return all leaf-cause rows in station order, deduplicated."""
    g = engine.graph
    root_children = [
        se for se in g.ses.values()
        if g.se_parent.get(se.id)
        and g.ses[g.se_parent[se.id]].short_name == "1"
    ]
    root_children.sort(key=lambda s: s.short_name)

    all_rows = []
    for se in root_children:
        all_rows.extend(engine._query_single(se.short_name))

    seen: set[str] = set()
    unique = []
    for r in all_rows:
        if r.no not in seen:
            seen.add(r.no)
            unique.append(r)
    return unique


def build_table(engine, col_widths: list[float], styles: dict) -> tuple[Table, int]:
    unique = _collect_rows(engine)

    # Group by process station (preserve order)
    from collections import OrderedDict
    stations: OrderedDict = OrderedDict()
    for r in unique:
        sid = r.process_se_id
        if sid not in stations:
            stations[sid] = []
        stations[sid].append(r)

    table_data = [_col_header_row(styles)]
    style_cmds = _base_style()
    ri = 1          # row 0 = column header
    data_n = 0

    for sid, rows in stations.items():
        first = rows[0]
        table_data.append(
            _station_row(
                first.component_or_process,
                first.function,
                first.characteristics,
                styles,
            )
        )
        style_cmds += _station_style(ri)
        ri += 1

        for r in rows:
            table_data.append(_data_row(r, styles))
            if data_n % 2 == 1:
                style_cmds += _alt_row_style(ri)
            ri += 1
            data_n += 1

    tbl = Table(
        table_data,
        colWidths=col_widths,
        repeatRows=1,
        splitByRow=True,
        hAlign="LEFT",
    )
    tbl.setStyle(TableStyle(style_cmds))
    return tbl, len(unique)


# ── Page template ─────────────────────────────────────────────────────────────

_HDR_H = 13 * mm   # height of the top header band


def _make_page_template(doc, font: str) -> PageTemplate:
    b   = _bold(font)
    w, h = landscape(A3)

    frame = Frame(
        _MARGIN, _MARGIN,
        w - 2 * _MARGIN,
        h - 2 * _MARGIN - _HDR_H,
        leftPadding=0, rightPadding=0,
        topPadding=0,  bottomPadding=0,
        id="main",
    )

    def _draw(canvas, doc):
        canvas.saveState()
        # Header band
        canvas.setFillColor(C_HDR_BG)
        canvas.rect(_MARGIN, h - _MARGIN - _HDR_H,
                    w - 2 * _MARGIN, _HDR_H, fill=1, stroke=0)
        # Title
        canvas.setFillColor(C_HDR_TEXT)
        canvas.setFont(b, 9)
        canvas.drawString(_MARGIN + 4 * mm, h - _MARGIN - 6.5 * mm,
                          "PROCESS FMEA")
        canvas.setFont(font, 7)
        canvas.drawString(_MARGIN + 4 * mm, h - _MARGIN - 10.5 * mm,
                          "PRODUCT: TMCU   ·   FMEA NO.: P100000LE1   ·   "
                          "DEPT.: ME/TEF1-CN   ·   DATE: 10/24/2025")
        # Page number
        canvas.setFont(font, 7)
        canvas.drawRightString(w - _MARGIN - 3 * mm,
                               h - _MARGIN - 8.5 * mm,
                               f"Page {doc.page}")
        canvas.restoreState()

    return PageTemplate(id="main", frames=[frame], onPage=_draw)


# ── Public API ────────────────────────────────────────────────────────────────

def export_pdf(xml_path: str | Path, output_path: str | Path) -> int:
    """
    Build the full PFMEA PDF from *xml_path* and write to *output_path*.
    Returns the number of data rows written.
    """
    from pfmea_engine import PFMEAEngine

    xml_path    = Path(xml_path)
    output_path = Path(output_path)

    if not xml_path.exists():
        raise FileNotFoundError(f"XML file not found: {xml_path}")

    print(f"Loading {xml_path.name} …", file=sys.stderr)
    engine = PFMEAEngine(xml_path)
    s = engine.stats()
    print(
        f"  {s['faults']} faults · {s['functions']} functions · "
        f"{s['structure_elements']} SEs · {s['actions']} actions · "
        f"{s['characteristics']} characteristics",
        file=sys.stderr,
    )

    font   = _register_fonts()
    styles = _make_styles(font)

    page_w, _   = landscape(A3)
    col_widths  = _col_widths(page_w)

    doc = BaseDocTemplate(
        str(output_path),
        pagesize=landscape(A3),
        leftMargin=_MARGIN,  rightMargin=_MARGIN,
        topMargin=_MARGIN + _HDR_H,
        bottomMargin=_MARGIN,
    )
    doc.addPageTemplates([_make_page_template(doc, font)])

    print("Building table …", file=sys.stderr)
    table, n_rows = build_table(engine, col_widths, styles)

    print(f"Rendering {n_rows} rows to PDF …", file=sys.stderr)
    doc.build([table, Spacer(1, 2 * mm)])

    size_kb = output_path.stat().st_size // 1024
    print(f"Done → {output_path}  ({size_kb} KB)", file=sys.stderr)
    return n_rows


# ── CLI ───────────────────────────────────────────────────────────────────────

_DEFAULT_XML = Path(__file__).parent / "P100000LE1_TMCU_V2.xml"
_DEFAULT_OUT = Path(__file__).parent / "P100000LE1_TMCU_PFMEA_export.pdf"


def _parse_args():
    p = argparse.ArgumentParser(
        description="Export PFMEA XML → PDF table",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    p.add_argument("--xml", default=str(_DEFAULT_XML),
                   help="Path to MSR-FMEA XML (default: %(default)s)")
    p.add_argument("-o", "--output", default=str(_DEFAULT_OUT),
                   help="Output PDF path (default: %(default)s)")
    return p.parse_args()


def main():
    args = _parse_args()
    try:
        export_pdf(args.xml, args.output)
    except FileNotFoundError as e:
        sys.exit(f"ERROR: {e}")


if __name__ == "__main__":
    main()
