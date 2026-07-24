#!/usr/bin/env python3
"""
PFMEA XML Attribute Reference Engine — CLI

Accepts any SHORT-NAME (reference ID) from the MSR-FMEA XML and returns every
logically connected attribute appearing in the same PFMEA row(s).

Usage
─────
  python main.py                                     interactive REPL
  python main.py -q "4310205.1.3.1"                  leaf cause fault → 1 row
  python main.py -q "4310205.1.1"                    failure mode     → all rows
  python main.py -q "4310205.1.3"                    function         → all rows
  python main.py -q "4310205"                        station          → all rows
  python main.py -q "4310205.1.3.1, 4310210.2.2.4"   multiple IDs     → union
  python main.py --export out.json -q "4310205"      save query results to JSON
  python main.py --export-pdf out.pdf                export full PFMEA to PDF
  python main.py --export-pdf out.pdf --xml Other.xml  PDF from different XML
  python main.py --export-rows out.json              export all rows to JSON
  python main.py --export-rows out.json --xml Other.xml  rows from different XML
  python main.py --export-graph graph.json           export XML graph (Cytoscape JSON)
  python main.py --export-graph graph.graphml --graph-format graphml  GraphML (recommended for Cytoscape)
  python main.py --export-graph graph.json --graph-format raw  plain nodes/edges JSON
  python main.py --export-style style.xml            export Cytoscape vizmap style XML
  python main.py --list-ids                          all SHORT-NAMEs + types
  python main.py --stats                             graph statistics
  python main.py --xml /path/to/Other.xml            different file
"""

import argparse
import json
import sys
from pathlib import Path

DEFAULT_XML = Path(__file__).parent / "P100000LE1_TMCU_V2.xml"
DEFAULT_PDF = Path(__file__).parent / "P100000LE1_TMCU_PFMEA_export.pdf"

_ENTITY_LABELS = {
    "fault":  "Fault",
    "func":   "Function",
    "se":     "Structure Element",
    "action": "Action",
    "char":   "Characteristic",
}


def parse_args():
    p = argparse.ArgumentParser(
        description="PFMEA XML Attribute Reference Engine",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    p.add_argument("--xml", default=str(DEFAULT_XML),
                   help="Path to the MSR-FMEA XML file (default: %(default)s)")
    p.add_argument("-q", "--query", metavar="ID",
                   help="Reference ID(s) to look up — comma or space separated")
    p.add_argument("-s", "--search", metavar="TEXT",
                   help="Free-text search across all node names (case-insensitive substring)")
    p.add_argument("--list-ids", action="store_true",
                   help="Print every SHORT-NAME in the XML with its entity type(s)")
    p.add_argument("--stats", action="store_true",
                   help="Print graph node counts")
    p.add_argument("--export", metavar="FILE.json",
                   help="Write query results to a JSON file instead of stdout")
    p.add_argument("--export-pdf", metavar="FILE.pdf", nargs="?",
                   const=str(DEFAULT_PDF),
                   help="Export the full PFMEA table to a PDF file "
                        f"(default path: {DEFAULT_PDF.name})")
    p.add_argument("--export-graph", metavar="FILE.json", nargs="?",
                   const="pfmea_graph.json",
                   help="Export the full XML graph to a Cytoscape.js JSON file "
                        "(default: pfmea_graph.json).  Open in Cytoscape desktop "
                        "via File → Import → Network from File.")
    p.add_argument("--graph-format", choices=["cytoscape", "graphml", "raw"],
                   default="cytoscape",
                   help="Graph format: 'cytoscape' (default, Cytoscape.js JSON), "
                        "'graphml' (recommended for Cytoscape desktop — preserves all "
                        "node attributes as table columns), or 'raw' (plain nodes/edges dict)")
    p.add_argument("--export-rows", metavar="FILE.json", nargs="?",
                   const="pfmea_rows.json",
                   help="Export all assembled PFMEA rows to a JSON file "
                        "(default: pfmea_rows.json).  Each element is a fully-assembled "
                        "row with every PDF column plus richer XML context fields.")
    p.add_argument("--export-style", metavar="FILE.xml", nargs="?",
                   const="pfmea_style.xml",
                   help="Export a Cytoscape 3.x vizmap style XML file "
                        "(default: pfmea_style.xml).  Import in Cytoscape desktop via "
                        "File → Import → Styles from File.")
    return p.parse_args()


def load_engine(xml_path: str):
    from pfmea_engine import PFMEAEngine
    path = Path(xml_path)
    if not path.exists():
        sys.exit(f"ERROR: XML file not found: {path}\n"
                 f"  Use --xml /path/to/file.xml to specify the correct path.")
    print(f"Loading {path.name} …", file=sys.stderr)
    engine = PFMEAEngine(path)
    s = engine.stats()
    print(
        f"  {s['faults']} faults · {s['functions']} functions · "
        f"{s['structure_elements']} structure elements · "
        f"{s['actions']} actions · {s['characteristics']} characteristics",
        file=sys.stderr,
    )
    return engine


def run_interactive(engine):
    print("\n╔══════════════════════════════════════════════════════════╗")
    print("║   PFMEA XML Attribute Reference Engine                    ║")
    print("╚══════════════════════════════════════════════════════════╝")
    print()
    print("  Enter a reference ID *or* any free-text phrase:")
    print("    Leaf cause fault   →  4310205.1.3.1      (1 row)")
    print("    Failure mode       →  4310205.1.1        (all rows with that FM)")
    print("    Function           →  4310205.1.3        (all rows for that function)")
    print("    Process station    →  4310205            (all rows for the station)")
    print("    Multiple IDs       →  4310205.1.3.1, 4310205.1.2.2")
    print("    Free-text phrase   →  Mini-wave selective soldering")
    print("                       →  operator not activate")
    print("                       →  WI definition")
    print()
    print("  Commands:  :ids   :stats   :pdf [file.pdf]   :export <file.json>   :help   :quit")
    print()

    while True:
        try:
            raw = input("Query > ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nBye!")
            break

        if not raw:
            continue

        cmd = raw.lower()

        if cmd in (":quit", ":q", "quit", "exit"):
            print("Bye!")
            break

        elif cmd == ":ids":
            ids = engine.all_ids()
            print(f"\n  {len(ids)} SHORT-NAMEs in this XML:\n")
            for sid in ids:
                types = ", ".join(
                    _ENTITY_LABELS.get(e, e) for e,
                    _ in sorted(set((e, eid) for e,
                    eid in engine.graph.sn_index[sid]))
                )
                print(f"    {sid:<35}  [{types}]")
            print()

        elif cmd == ":stats":
            s = engine.stats()
            print()
            for k, v in s.items():
                print(f"    {k:<30}: {v}")
            print()

        elif cmd.startswith(":pdf"):
            parts = raw.split(None, 1)
            out_path = parts[1].strip() if len(parts) > 1 else str(DEFAULT_PDF)
            _do_export_pdf(engine.graph._xml_path if hasattr(engine.graph, '_xml_path')
                           else DEFAULT_XML, out_path)

        elif cmd.startswith(":export "):
            parts = raw.split(None, 1)
            if len(parts) < 2:
                print("  Usage: :export <filename.json>  (run a query first)")
            else:
                print("  Run a query first, then use --export on the command line.")

        elif cmd == ":help":
            print(__doc__)

        else:
            import re as _re
            tokens = [t.strip() for t in raw.replace(',', ' ').split() if t.strip()]
            is_id_query = all(_re.match(r'^[\d.]+$', t) for t in tokens)

            if is_id_query:
                rows = engine.query(raw)
                engine.print_results(rows)
            else:
                rows, summary = engine.search_text(raw)
                engine.print_results(rows, match_summary=summary)


def _do_export_pdf(xml_path, out_path):
    try:
        from pfmea_pdf_exporter import export_pdf
    except ImportError:
        print("ERROR: pfmea_pdf_exporter.py not found. "
              "Make sure it is in the same directory as main.py.", file=sys.stderr)
        return
    try:
        export_pdf(xml_path, out_path)
    except Exception as e:
        print(f"ERROR during PDF export: {e}", file=sys.stderr)


def _do_export_graph(xml_path: str, out_path: str, fmt: str = "cytoscape") -> None:
    """Export the parsed PFMEA graph to GraphML, Cytoscape JSON, or raw JSON."""
    from pfmea_parser import PFMEAGraph
    path = Path(xml_path)
    if not path.exists():
        sys.exit(f"ERROR: XML file not found: {path}\n"
                 f"  Use --xml /path/to/file.xml to specify the correct path.")
    print(f"Loading {path.name} …", file=sys.stderr)
    g = PFMEAGraph.load(path)
    s = g.stats()
    print(
        f"  {s['faults']} faults · {s['functions']} functions · "
        f"{s['structure_elements']} SEs · {s['actions']} actions · "
        f"{s['characteristics']} characteristics",
        file=sys.stderr,
    )
    if fmt == "graphml":
        print("Building GraphML …", file=sys.stderr)
        summary = g.export_graphml(out_path)
        print(
            f"Done → {summary['path']}  "
            f"({summary['nodes']} nodes · {summary['edges']} edges · "
            f"{summary['size_kb']} KB)",
            file=sys.stderr,
        )
        print(
            "  1. Import network:  File → Import → Network from File → .graphml\n"
            "  2. Import style:    File → Import → Styles from File  → .xml\n"
            "  3. Apply layout:    Layout → Prefuse Force Directed (or CoSE)",
            file=sys.stderr,
        )
    else:
        print(f"Building graph ({fmt} format) …", file=sys.stderr)
        summary = g.export_graph(out_path, fmt=fmt)
        print(
            f"Done → {summary['path']}  "
            f"({summary['nodes']} nodes · {summary['edges']} edges · "
            f"{summary['size_kb']} KB)",
            file=sys.stderr,
        )
        if fmt == "cytoscape":
            print(
                "  Open in Cytoscape desktop:  "
                "File → Import → Network from File → select the .json\n"
                "  Note: use --graph-format graphml for full attribute support.",
                file=sys.stderr,
            )


def _do_export_rows(xml_path: str, out_path: str) -> None:
    """Assemble all PFMEA rows and write them to a JSON file."""
    from pfmea_engine import PFMEAEngine
    path = Path(xml_path)
    if not path.exists():
        sys.exit(f"ERROR: XML file not found: {path}\n"
                 f"  Use --xml /path/to/file.xml to specify the correct path.")
    print(f"Loading {path.name} …", file=sys.stderr)
    engine = PFMEAEngine(path)
    s = engine.stats()
    print(
        f"  {s['faults']} faults · {s['functions']} functions · "
        f"{s['structure_elements']} structure elements · "
        f"{s['actions']} actions · {s['characteristics']} characteristics",
        file=sys.stderr,
    )
    print("Assembling rows …", file=sys.stderr)
    summary = engine.export_rows(out_path)
    print(
        f"Done → {summary['path']}  ({summary['rows']} rows · {summary['size_kb']} KB)",
        file=sys.stderr,
    )


def _do_export_style(xml_path: str, out_path: str) -> None:
    """Export a Cytoscape 3.x vizmap XML style file."""
    from pfmea_parser import PFMEAGraph
    path = Path(xml_path)
    if not path.exists():
        sys.exit(f"ERROR: XML file not found: {path}\n"
                 f"  Use --xml /path/to/file.xml to specify the correct path.")
    # Style export only needs the graph for the lookup tables — but we
    # load it anyway so the style is always in sync with the actual data.
    print(f"Loading {path.name} …", file=sys.stderr)
    g = PFMEAGraph.load(path)
    summary = g.export_cytoscape_style(out_path)
    print(f"Done → {summary['path']}  ({summary['size_kb']} KB)", file=sys.stderr)
    print(
        "  Import in Cytoscape desktop:  "
        "File → Import → Styles from File → select the .xml",
        file=sys.stderr,
    )


def main():
    args = parse_args()

    # PDF export
    if args.export_pdf is not None:
        _do_export_pdf(args.xml, args.export_pdf)
        return

    # Graph export (Cytoscape JSON or raw nodes/edges)
    if args.export_graph is not None:
        _do_export_graph(args.xml, args.export_graph, fmt=args.graph_format)
        return

    # Cytoscape vizmap style XML
    if args.export_style is not None:
        _do_export_style(args.xml, args.export_style)
        return

    # Rows export (all assembled PFMEA rows)
    if args.export_rows is not None:
        _do_export_rows(args.xml, args.export_rows)
        return

    engine = load_engine(args.xml)

    if args.stats:
        s = engine.stats()
        for k, v in s.items():
            print(f"{k}: {v}")
        return

    if args.list_ids:
        for sid in engine.all_ids():
            entries = engine.graph.sn_index[sid]
            types = ", ".join(
                _ENTITY_LABELS.get(e, e)
                for e, _ in sorted({(e, eid) for e, eid in entries})
            )
            print(f"{sid:<40} [{types}]")
        return

    if args.query:
        import re as _re
        tokens = [t.strip() for t in args.query.replace(',', ' ').split() if t.strip()]
        is_id_query = all(_re.match(r'^[\d.]+$', t) for t in tokens)

        if is_id_query:
            rows = engine.query(args.query)
            summary = None
        else:
            rows, summary = engine.search_text(args.query)

        if args.export:
            data = [r.to_dict() for r in rows]
            with open(args.export, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=2)
            print(f"Exported {len(rows)} row(s) to {args.export}", file=sys.stderr)
        else:
            engine.print_results(rows, match_summary=summary)
        sys.exit(0 if rows else 1)

    if args.search:
        rows, summary = engine.search_text(args.search)
        if args.export:
            data = [r.to_dict() for r in rows]
            with open(args.export, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=2)
            print(f"Exported {len(rows)} row(s) to {args.export}", file=sys.stderr)
        else:
            engine.print_results(rows, match_summary=summary)
        sys.exit(0 if rows else 1)

    run_interactive(engine)


if __name__ == "__main__":
    main()