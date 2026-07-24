# PFMEA XML Attribute Reference Engine

A lightweight Python tool (standard library + `reportlab` for PDF export) that
accepts any reference ID or free-text phrase from an MSR-FMEA XML file and
returns every logically connected attribute that belongs in the same PFMEA row
— exactly as displayed in the PDF, plus richer graph context from the XML source.

---

## Background

The XML stores the PFMEA as a **directed graph** of five entity types:

```
FM-STRUCTURE-ELEMENT   process station / actor
FM-FUNCTION            what the station or actor does
FM-FAULT               failure effect / failure mode / leaf cause
FM-ACTION              prevention or detection task
FM-CHARACTERISTIC      measurable product/process attribute
```

The PDF is one flattened view of that graph — each row is a single traversed
path from effect → failure mode → leaf cause, resolved through the function
and structure element hierarchy. This engine rebuilds every such path from
any starting point in the graph.

Graph shape (TMCU XML):

| Entity | Count | Notes |
|---|---|---|
| Structure Elements | 124 | 1 root · 21 stations · 102 actors |
| Functions | 195 | ~68 station-level · ~133 actor-level (cause) |
| Faults | 598 | 31 effect · 140 mode · 408 leaf · 19 orphan leaf |
| Actions | 1 281 | 542 prevention · 739 detection |
| Characteristics | 117 | 63 process · 54 product |
| **Assembled rows** | **420** | deduplicated, in station order |

---

## What It Returns

For any input the engine resolves the full row:

| Field | Description | XML Source |
|---|---|---|
| `no` | Reference ID (NO. column) | Leaf cause fault `SHORT-NAME` |
| `component_or_process` | Process station name | Process `FM-STRUCTURE-ELEMENT` |
| `function` | Station-level function | Process `FM-FUNCTION` |
| `failure_mode` | Failure mode | Parent fault (1 level up via `FM-CAUSES`) |
| `c` | Characteristic flag | `FM-CLASSIFICATION` palette row |
| `failure_effects` | Failure effect | Top fault (walk up `FM-CAUSES` chain) |
| `failure_cause` | Leaf cause description | Leaf `FM-FAULT` |
| `failure_prevention` | Prevention action name(s) | `FM-ACTION-OCCURRENCE` |
| `failure_detection` | Detection action name(s) | `FM-ACTION-DETECT` |
| `s` / `o` / `d` / `ap` | Risk ratings | `FM-SIGNIFICANCE`, `FM-TASK-SET` |
| **`actor`** | Actor sub-element name | Actor `FM-STRUCTURE-ELEMENT` |
| **`cause_function`** | Cause function name | Cause `FM-FUNCTION` |
| **`prevention_actions`** | Action objects with state | `FM-ACTION` + `FM-ACTION-STATE` |
| **`detection_actions`** | Action objects with state | `FM-ACTION` + `FM-ACTION-STATE` |
| **`actions_rd`** | Actions carrying R:/D: data | `TEAM-MEMBER-REF`, `FM-TASK-SCHEDULE` |
| **`characteristics`** | Station characteristics | `FM-CHARACTERISTIC` |
| **`fault_annotation`** | Annotation on cause fault | `ANNOTATIONS` |
| **`effect_annotation`** | Annotation on effect fault | `ANNOTATIONS` |
| All `*_id` fields | SHORT-NAME cross-references | Every resolved node |

---

## Accepted Input Types

The engine accepts **two kinds of input** — reference IDs and free-text phrases.
Input type is detected automatically: if your input contains only digits and
dots it is treated as an ID lookup; anything else triggers a text search.

### Reference IDs (SHORT-NAMEs)

| Input type | Example | Rows returned |
|---|---|---|
| Leaf cause fault | `4310205.1.3.1` | 1 row |
| Failure mode fault | `4310205.1.1` | all rows with that failure mode |
| Function | `4310205.1.3` | all rows referencing that function |
| Process station | `4310205` | all rows under that station |
| Characteristic | `4310205.2` | all rows for the owning station |
| Multiple IDs (comma or space) | `4310205.1.3.1, 4310205.1.2.2` | union |

### Free-Text Phrases

Any phrase containing letters triggers a **case-insensitive substring search**
across all node name fields in the graph:

| Node type searched | Examples of matching phrases |
|---|---|
| Process station / actor names | `Mini-wave selective soldering`, `Flying probe` |
| Function names | `Electrically test L,C,R`, `activate start button` |
| Fault names (effects, modes, causes) | `PCBA not tested`, `operator not activate` |
| Action names | `WI definition`, `X-ray inspection`, `AOI` |
| Characteristic names and values | `solder joint quality`, `BOM` |

---

## Setup

Requires **Python 3.10+**.

For the query engine, REPL, and all graph/row exports:

```bash
# No pip installs needed — standard library only
cp P100000LE1_TMCU_V2.xml your_folder_name/
cd your_folder_name
```

For PDF export, install `reportlab`:

```bash
pip install reportlab
```

---

## Usage

### PDF Export

Export the **full PFMEA table** — all 420 rows across all 21 process stations
— to a landscape A3 PDF with every XML field included.

**Columns exported:**
`NO.` | `Component/Process` | `Function` | `Failure Mode` | `C` |
`Failure Effects` | `Failure Cause` | `Failure Prevention` | `Failure Detection` |
`S` | `O` | `D` | `AP` | `Actions R:/D:`

**Extra XML context shown in cells:**

| Cell | Extra fields included |
|---|---|
| Failure Effects | `S:` rating prefix · annotation note if present |
| Failure Cause | `[actor]` label · *(cause function)* in italics · annotation note if present |
| Prevention / Detection | Each action on its own line · `[state]` sub-line |
| Actions R:/D: | Responsible person · due date · completed date per action |

**Station header rows** appear before each group of rows, showing the station
name, process function, and all associated characteristics (`name → value`).

```bash
# Export to default filename (P100000LE1_TMCU_PFMEA_export.pdf)
python main.py --export-pdf

# Export to a custom path
python main.py --export-pdf my_output.pdf

# Export from a different XML file
python main.py --xml /path/to/Other.xml --export-pdf other_output.pdf

# Run the standalone exporter directly
python pfmea_pdf_exporter.py
python pfmea_pdf_exporter.py -o my_output.pdf
python pfmea_pdf_exporter.py --xml Other.xml -o other_output.pdf
```

**From the interactive REPL:**

```
Query > :pdf                        # export to default path
Query > :pdf /path/to/output.pdf    # export to custom path
```

---

### Rows Export

Export all 420 assembled PFMEA rows to a JSON file. Each element is a fully
assembled `PFMEARow` — every PDF column plus richer XML context fields (actor,
cause function, action details with state / R: / D:, characteristics,
annotations, all ID cross-references).

```bash
# Export to default filename (pfmea_rows.json)
python main.py --export-rows

# Export to a custom path
python main.py --export-rows my_rows.json

# Export from a different XML file
python main.py --xml /path/to/Other.xml --export-rows other_rows.json
```

**Output structure:**

```json
{
  "generator": "pfmea_engine",
  "row_count": 420,
  "rows": [
    {
      "no": "4310422.3.1.1",
      "component_or_process": "...",
      "failure_mode": "...",
      "failure_cause": "...",
      "s": "9", "o": "3", "d": "3", "ap": "L",
      "actor": "Operator",
      "cause_function": "...",
      "prevention_actions": [ {"name": "...", "state": "finished", ...} ],
      "detection_actions":  [ ... ],
      "characteristics":    [ ... ],
      ...
    }
  ]
}
```

---

### Graph Export

Export the full XML graph — all 2 315 nodes and 3 038 edges — for visual
exploration in Cytoscape desktop or other graph tools.

Three formats are available via `--graph-format`:

| Format | Flag | Best for |
|---|---|---|
| `graphml` | `--graph-format graphml` | **Cytoscape desktop** — preserves all node attributes as table columns; required for style mappings to work |
| `cytoscape` | *(default)* | Cytoscape.js web library or other JSON-based tools |
| `raw` | `--graph-format raw` | Custom processing, NetworkX, scripting |

```bash
# GraphML — recommended for Cytoscape desktop
python main.py --export-graph pfmea.graphml --graph-format graphml

# Cytoscape.js JSON (default)
python main.py --export-graph pfmea.json

# Raw nodes/edges JSON
python main.py --export-graph pfmea_raw.json --graph-format raw

# Different XML file
python main.py --xml /path/to/Other.xml --export-graph other.graphml --graph-format graphml
```

**Node attributes in the exported graph:**

| Attribute | Description |
|---|---|
| `label` | SHORT-NAME (human-readable ID) |
| `name` | LONG-NAME (full English description) |
| `type` | `se` · `function` · `fault` · `action` · `characteristic` |
| `node_class` | Combined type+subtype for style mapping (e.g. `fault_leaf`, `se_station`) |
| `fault_type` | `effect` · `mode` · `leaf` · `orphan_leaf` |
| `se_type` | `root` · `station` · `actor` |
| `action_type` | `FM-ACTION-OCCURRENCE` · `FM-ACTION-DETECT` |
| `s` / `o` / `d` / `ap` | Risk ratings (leaf faults only) |
| `state` | Action completion state |

**Edge relation types:**

| Relation | Direction | Meaning |
|---|---|---|
| `se_decomposition` | parent SE → child SE | hierarchy containment |
| `has_function` | SE → function | SE owns this function |
| `has_characteristic` | SE → characteristic | SE owns this characteristic |
| `fault_cause` | fault → cause fault | FM-CAUSES (top-down) |
| `fault_owner` | function → fault | function owns this fault |
| `prevention_action` | leaf fault → action | TaskSet prevention link |
| `detection_action` | leaf fault → action | TaskSet detection link |

---

### Style Export (Cytoscape)

Export a Cytoscape 3.x vizmap XML style file that colour-codes and shapes
nodes by `node_class`. Designed to be used alongside the GraphML export.

```bash
# Export to default filename (pfmea_style.xml)
python main.py --export-style

# Export to a custom path
python main.py --export-style my_style.xml
```

**Workflow in Cytoscape desktop:**

```bash
# 1. Generate both files
python main.py --export-graph pfmea.graphml --graph-format graphml
python main.py --export-style pfmea_style.xml
```

Then in Cytoscape:

1. **Import network:** `File → Import → Network from File` → select `pfmea.graphml`
2. **Import style:** `File → Import → Styles from File` → select `pfmea_style.xml`  
   Then in the Style panel select **PFMEA** from the style dropdown.
3. **Apply layout:** `Layout → Prefuse Force Directed` (or CoSE)

**Visual encoding:**

| node_class | Shape | Colour |
|---|---|---|
| `se_root` | Hexagon | Dark navy `#1F3864` |
| `se_station` | Rectangle | Blue `#2E75B6` |
| `se_actor` | Rectangle | Light blue `#5B9BD5` |
| `function` | Ellipse | Teal `#1D9E75` |
| `fault_effect` | Diamond | Deep red `#C00000` |
| `fault_mode` | Diamond | Coral `#D85A30` |
| `fault_leaf` | Diamond | Light coral `#E8916E` |
| `fault_orphan_leaf` | Diamond | Light coral + red border |
| `action_prevention` | Rounded rect | Amber `#BA7517` |
| `action_detection` | Rounded rect | Yellow `#F2C668` |
| `characteristic` | Triangle | Green `#639922` |

---

### Interactive REPL

Start the REPL with no arguments and type any ID or phrase at the prompt:

```
$ python main.py

  Enter a reference ID *or* any free-text phrase:
    Leaf cause fault   →  4310205.1.3.1
    Failure mode       →  4310205.1.1
    Function           →  4310205.1.3
    Process station    →  4310205
    Multiple IDs       →  4310205.1.3.1, 4310205.1.2.2
    Free-text phrase   →  Mini-wave selective soldering
                       →  operator not activate
                       →  WI definition

  Commands:  :ids   :stats   :pdf [file.pdf]   :export <file.json>   :help   :quit
```

**REPL commands:**

| Command | Description |
|---|---|
| `:ids` | List every SHORT-NAME in the XML with its entity type |
| `:stats` | Print node counts for all entity types |
| `:pdf [path]` | Export full PFMEA to PDF (default: `P100000LE1_TMCU_PFMEA_export.pdf`) |
| `:help` | Show usage help |
| `:quit` or `:q` | Exit |

---

### One-Shot CLI

#### ID lookup

```bash
# Single leaf cause — returns 1 row
python main.py -q "4310205.1.3.1"

# Failure mode — returns all rows that share that failure mode
python main.py -q "4310205.1.1"

# Process station — returns all rows under that station
python main.py -q "4310205"

# Multiple IDs — returns the union of all matching rows
python main.py -q "4310205.1.3.1, 4310205.1.2.2"
```

#### Text search

```bash
# Search by process station name
python main.py -s "Mini-wave selective soldering"

# Search by a word in a fault or function name
python main.py -s "operator not activate"
python main.py -s "PCBA not tested"

# Search by action name
python main.py -s "WI definition"

# -q also accepts text (auto-detected)
python main.py -q "Mini-wave selective soldering"
python main.py -q "AOI"
```

#### All export flags

```bash
# Export query results to JSON
python main.py -q "4310205" --export station.json

# Export full PFMEA table to PDF
python main.py --export-pdf
python main.py --export-pdf my_fmea.pdf

# Export all assembled rows to JSON
python main.py --export-rows
python main.py --export-rows my_rows.json

# Export graph — GraphML (recommended for Cytoscape desktop)
python main.py --export-graph pfmea.graphml --graph-format graphml

# Export graph — Cytoscape.js JSON (default)
python main.py --export-graph pfmea.json

# Export graph — raw nodes/edges JSON
python main.py --export-graph pfmea_raw.json --graph-format raw

# Export Cytoscape vizmap style XML
python main.py --export-style
python main.py --export-style my_style.xml

# Utilities
python main.py --list-ids           # all SHORT-NAMEs with entity types
python main.py --stats              # node counts

# Use a different XML file (works with all export flags)
python main.py --xml /path/to/Other.xml --export-rows other_rows.json
python main.py --xml /path/to/Other.xml --export-graph other.graphml --graph-format graphml
```

---

### Python API

```python
from pfmea_engine import PFMEAEngine
from pfmea_parser import PFMEAGraph

# ── Query engine ──────────────────────────────────────────────────────────────

engine = PFMEAEngine("P100000LE1_TMCU_V2.xml")

# ID lookup
rows = engine.query("4310205.1.3.1")        # leaf cause  → 1 row
rows = engine.query("4310205.1.1")          # failure mode → all rows
rows = engine.query("4310205")              # station      → all rows

# Free-text search
rows = engine.query("Mini-wave selective soldering")
rows, match_summary = engine.search_text("WI definition")

# All rows (station order, deduplicated)
rows = engine.all_rows()                    # 420 rows

# Export all rows to JSON
summary = engine.export_rows("pfmea_rows.json")
# → {"path": "...", "rows": 420, "size_kb": 1250}

# Working with rows
for row in rows:
    print(row.no, row.component_or_process, row.function)
    print(row.failure_effects, row.failure_mode, row.failure_cause)
    print(row.s, row.o, row.d, row.ap)
    print(row.actor, row.cause_function)
    for a in row.prevention_actions:
        print(a.name, a.state, a.responsible, a.due_date)
    for ch in row.characteristics:
        print(ch.name, ch.value)
    print(row.to_dict())   # fully serialisable dict

# ── Graph (parser level) ──────────────────────────────────────────────────────

g = PFMEAGraph.load("P100000LE1_TMCU_V2.xml")

# Plain dict — nodes + edges
data = g.to_dict()
# → {"nodes": [...], "edges": [...], "node_count": 2315, "edge_count": 3038}

# Cytoscape.js JSON dict (with embedded style array)
cy = g.to_cytoscape_json()

# Write GraphML (recommended for Cytoscape desktop)
summary = g.export_graphml("pfmea.graphml")
# → {"path": "...", "nodes": 2315, "edges": 3038, "size_kb": 1150}

# Write Cytoscape.js JSON file
summary = g.export_graph("pfmea.json", fmt="cytoscape")   # or fmt="raw"

# Write Cytoscape vizmap style XML
summary = g.export_cytoscape_style("pfmea_style.xml")

# ── PDF export ────────────────────────────────────────────────────────────────

from pfmea_pdf_exporter import export_pdf
n_rows = export_pdf("P100000LE1_TMCU_V2.xml", "output.pdf")
print(f"Exported {n_rows} rows")
```

---

## Files

| File | Purpose |
|---|---|
| `pfmea_parser.py` | Parses XML into an in-memory graph; builds all reverse-lookup maps; graph serialisation (`to_dict`, `export_graphml`, `export_graph`, `export_cytoscape_style`) |
| `pfmea_engine.py` | Traverses the graph; assembles `PFMEARow` objects; text search; `all_rows()` and `export_rows()` |
| `pfmea_pdf_exporter.py` | Renders the full PFMEA table to a landscape A3 PDF |
| `main.py` | Interactive REPL and one-shot CLI (`--export-pdf`, `--export-rows`, `--export-graph`, `--export-style`) |

---

## Reuse with a Different FMEA File

Drop in any MSR-FMEA XML that follows the same schema:

```bash
python main.py --xml /path/to/OtherProject.xml
python main.py --xml /path/to/OtherProject.xml -s "reflow oven"
python main.py --xml /path/to/OtherProject.xml --export-pdf other.pdf
python main.py --xml /path/to/OtherProject.xml --export-rows other_rows.json
python main.py --xml /path/to/OtherProject.xml --export-graph other.graphml --graph-format graphml
python main.py --xml /path/to/OtherProject.xml --export-style other_style.xml
```

Or in Python:

```python
engine = PFMEAEngine("/path/to/OtherProject.xml")
rows   = engine.all_rows()
engine.export_rows("other_rows.json")

g = PFMEAGraph.load("/path/to/OtherProject.xml")
g.export_graphml("other.graphml")
g.export_cytoscape_style("other_style.xml")

from pfmea_pdf_exporter import export_pdf
export_pdf("/path/to/OtherProject.xml", "other.pdf")
```
