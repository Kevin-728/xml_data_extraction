"""
pfmea_engine.py
───────────────
Row assembler and search engine for the PFMEA XML graph.

Given ANY reference ID (SHORT-NAME) from the XML — whether it belongs to a
fault, function, structure element, or characteristic, at any hierarchy level
— the engine traverses the graph and returns one or more fully-assembled
PFMEA rows that correspond to the PDF output layout, enriched with extra
XML graph context.

PFMEARow fields
───────────────
  PDF-equivalent columns:
    no                    Reference ID  (leaf cause fault SHORT-NAME)
    component_or_process  Process station name
    function              Process-level function name
    failure_mode          Failure mode name
    c                     Characteristic classification flag
    failure_effects       Failure effect name
    failure_cause         Leaf cause fault name
    failure_prevention    Prevention action name(s)  [joined string]
    failure_detection     Detection action name(s)   [joined string]
    s / o / d / ap        Risk ratings
    actions               Any open/planned action names

  Extra XML graph context:
    actor                 Sub-element actor name  (e.g. "Operator")
    cause_function        Direct function owning the cause  (e.g. "Operator activate start button")
    prevention_actions    List of ActionDetail objects with state
    detection_actions     List of ActionDetail objects with state
    characteristics       List of CharacteristicNode objects from the process SE
    fault_annotation      Annotation text on the leaf cause fault (if any)
    effect_annotation     Annotation text on the effect fault (if any)

    cause_id              SHORT-NAME of the leaf cause fault
    failure_mode_id       SHORT-NAME of the failure mode fault
    effect_id             SHORT-NAME of the effect fault
    process_se_id         SHORT-NAME of the process station
    function_id           SHORT-NAME of the process-level function
    actor_id              SHORT-NAME of the actor sub-SE
    cause_function_id     SHORT-NAME of the cause function
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Optional

from pfmea_parser import PFMEAGraph, FaultNode, ActionDetail, CharacteristicNode


# ── Output row ────────────────────────────────────────────────────────────────

@dataclass
class PFMEARow:
    # ── PDF-matching columns ──────────────────────────────────────────────
    no:                   str = ""
    component_or_process: str = ""
    function:             str = ""
    failure_mode:         str = ""
    c:                    str = ""
    failure_effects:      str = ""
    failure_cause:        str = ""
    failure_prevention:   str = ""   # semicolon-joined for display
    failure_detection:    str = ""   # semicolon-joined for display
    s:                    str = ""
    o:                    str = ""
    d:                    str = ""
    ap:                   str = ""
    actions:              str = ""

    # ── Richer XML context ────────────────────────────────────────────────
    actor:                str = ""   # sub-element name (e.g. "Operator")
    cause_function:       str = ""   # function owning the cause fault
    prevention_actions:   list = field(default_factory=list)   # list[ActionDetail]
    detection_actions:    list = field(default_factory=list)   # list[ActionDetail]
    actions_rd:           list = field(default_factory=list)   # list[ActionDetail] with R:/D: data
    characteristics:      list = field(default_factory=list)   # list[CharacteristicNode]
    fault_annotation:     str = ""
    effect_annotation:    str = ""

    # ── ID cross-references ───────────────────────────────────────────────
    cause_id:             str = ""
    failure_mode_id:      str = ""
    effect_id:            str = ""
    process_se_id:        str = ""
    function_id:          str = ""
    actor_id:             str = ""
    cause_function_id:    str = ""

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        # Convert dataclass list items to plain dicts
        d['prevention_actions'] = [vars(a) for a in self.prevention_actions]
        d['detection_actions']  = [vars(a) for a in self.detection_actions]
        d['actions_rd']         = [vars(a) for a in self.actions_rd]
        d['characteristics']    = [vars(c) for c in self.characteristics]
        return d


# ── Engine ────────────────────────────────────────────────────────────────────

class PFMEAEngine:
    """
    Loads and queries an MSR-FMEA XML file.

    engine = PFMEAEngine("P100000LE1_TMCU_V2.xml")
    rows = engine.query("4310205.1.3.1")

    Accepted inputs (any SHORT-NAME from the XML):
      Leaf cause fault     "4310205.1.3.1"      → 1 row
      Failure mode fault   "4310205.1.1"         → all rows with that FM
      Function             "4310205.1.3"         → all rows referencing it
      Process station      "4310205"             → all rows for that station
      Multiple IDs         "4310205.1.3.1, 4310205.1.2.2"  → union
    """

    def __init__(self, xml_path: str | Path):
        self.graph = PFMEAGraph.load(xml_path)

    # ── Public API ────────────────────────────────────────────────────────

    def query(self, input_str: str) -> list[PFMEARow]:
        """Return all PFMEA rows for any SHORT-NAME(s) or free-text phrase.

        Auto-detection rules
        ─────────────────────
        • If every comma/space-separated token looks like a SHORT-NAME
          (digits and dots only) → treat as ID lookup (existing behaviour).
        • Otherwise → treat the whole string as a free-text search phrase
          and delegate to search_text().
        """
        import re
        tokens = [t.strip() for t in input_str.replace(',', ' ').split() if t.strip()]
        id_pattern = re.compile(r'^[\d.]+$')
        all_ids = all(id_pattern.match(t) for t in tokens)

        if all_ids:
            seen: dict[str, PFMEARow] = {}
            for token in tokens:
                for row in self._query_single(token):
                    if row.no not in seen:
                        seen[row.no] = row
            return list(seen.values())
        else:
            rows, _ = self.search_text(input_str)
            return rows

    def search_text(self, phrase: str) -> tuple[list[PFMEARow], list[str]]:
        """Case-insensitive substring search across all node name fields.

        Searches:
          • FM-STRUCTURE-ELEMENT  names  (process stations, actors)
          • FM-FUNCTION           names
          • FM-FAULT              names  (effects, failure modes, causes)
          • FM-ACTION             names
          • FM-CHARACTERISTIC     names + value

        Returns
        ───────
          (rows, match_summary)
            rows          — deduplicated list of PFMEARow objects
            match_summary — human-readable list of matched node descriptions
        """
        g = self.graph
        needle = phrase.strip().lower()
        if not needle:
            return [], []

        leaf_faults: list[FaultNode] = []
        match_summary: list[str] = []
        seen_match_ids: set[str] = set()

        def _add_match(label: str, node_id: str) -> None:
            if node_id not in seen_match_ids:
                seen_match_ids.add(node_id)
                match_summary.append(label)

        # ── Structure elements ────────────────────────────────────────
        for se in g.ses.values():
            if needle in se.name.lower():
                _add_match(f"SE  [{se.short_name}]  {se.name}", se.id)
                for fid in self._collect_se_faults(se):
                    fa = g.faults.get(fid)
                    if fa is None:
                        continue
                    if g.is_leaf_fault(fa):
                        leaf_faults.append(fa)
                    else:
                        leaf_faults.extend(g.get_all_leaf_causes(fa.id))

        # ── Functions ─────────────────────────────────────────────────
        for fn in g.funcs.values():
            if needle in fn.name.lower():
                _add_match(f"FN  [{fn.short_name}]  {fn.name}", fn.id)
                for fid in fn.fault_ids:
                    fa = g.faults.get(fid)
                    if fa is None:
                        continue
                    if g.is_leaf_fault(fa):
                        leaf_faults.append(fa)
                    else:
                        leaf_faults.extend(g.get_all_leaf_causes(fa.id))

        # ── Faults (effects / failure modes / causes) ──────────────────
        for fa in g.faults.values():
            if needle in fa.name.lower():
                _add_match(f"FA  [{fa.short_name}]  {fa.name}", fa.id)
                if g.is_leaf_fault(fa):
                    leaf_faults.append(fa)
                else:
                    leaf_faults.extend(g.get_all_leaf_causes(fa.id))

        # ── Actions ───────────────────────────────────────────────────
        for ac in g.actions.values():
            if needle in ac.name.lower():
                _add_match(f"AC  [{ac.short_name}]  {ac.name}", ac.id)
                # Find leaf faults whose task-set references this action
                for fa in g.faults.values():
                    if g.is_leaf_fault(fa) and fa.task_set:
                        ts = fa.task_set
                        if ac.id in ts.prevention_ids or ac.id in ts.detection_ids:
                            leaf_faults.append(fa)

        # ── Characteristics ───────────────────────────────────────────
        for ch in g.chars.values():
            if needle in ch.name.lower() or needle in (ch.value or '').lower():
                _add_match(f"CH  [{ch.short_name}]  {ch.name}", ch.id)
                for se in g.ses.values():
                    if ch.id in se.char_ids:
                        for fid in self._collect_se_faults(se):
                            fa = g.faults.get(fid)
                            if fa is None:
                                continue
                            if g.is_leaf_fault(fa):
                                leaf_faults.append(fa)
                            else:
                                leaf_faults.extend(g.get_all_leaf_causes(fa.id))

        # Deduplicate leaf faults, preserving order
        seen_ids: set[str] = set()
        unique: list[FaultNode] = []
        for lf in leaf_faults:
            if lf.id not in seen_ids:
                seen_ids.add(lf.id)
                unique.append(lf)

        rows = [self._assemble_row(lf) for lf in unique]
        return rows, match_summary

    def all_ids(self) -> list[str]:
        return sorted(self.graph.sn_index.keys())

    def stats(self) -> dict:
        return self.graph.stats()

    def all_rows(self) -> list[PFMEARow]:
        """Return every PFMEA row in station order, deduplicated by leaf SHORT-NAME.

        Iterates the 21 process station SEs in SHORT-NAME order (matching the
        PDF layout), assembles every leaf-cause row under each station, and
        removes any duplicates that arise from shared fault references.
        """
        g = self.graph
        station_ses = sorted(
            (
                se for se in g.ses.values()
                if g.se_parent.get(se.id)
                and g.ses[g.se_parent[se.id]].short_name == "1"
            ),
            key=lambda s: s.short_name,
        )
        seen: set[str] = set()
        rows: list[PFMEARow] = []
        for se in station_ses:
            for row in self._query_single(se.short_name):
                if row.no not in seen:
                    seen.add(row.no)
                    rows.append(row)
        return rows

    def export_rows(self, output_path: str | Path) -> dict:
        """Write all assembled PFMEA rows to a JSON file.

        Each element in the output array is a fully-assembled PFMEARow dict
        (identical to ``row.to_dict()``), in station order.  Rows include
        every PDF column plus the richer XML context fields (actor, cause
        function, action details with state / R: / D:, characteristics, etc.).

        Parameters
        ──────────
        output_path : destination file path

        Returns
        ───────
        {"path": str, "rows": int, "size_kb": int}
        """
        import json
        output_path = Path(output_path)
        rows = self.all_rows()
        data = {
            "generator":  "pfmea_engine",
            "row_count":  len(rows),
            "rows":       [r.to_dict() for r in rows],
        }
        with open(output_path, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        size_kb = output_path.stat().st_size // 1024
        return {"path": str(output_path), "rows": len(rows), "size_kb": size_kb}

    # ── Single-token dispatch ─────────────────────────────────────────────

    def _query_single(self, sn: str) -> list[PFMEARow]:
        g = self.graph
        hits = g.sn_index.get(sn, [])
        if not hits:
            return []

        leaf_faults: list[FaultNode] = []

        for etype, eid in hits:
            if etype == 'fault':
                fa = g.faults[eid]
                if g.is_leaf_fault(fa):
                    leaf_faults.append(fa)
                else:
                    leaf_faults.extend(g.get_all_leaf_causes(fa.id))

            elif etype == 'func':
                fn = g.funcs[eid]
                for fid in fn.fault_ids:
                    fa = g.faults.get(fid)
                    if fa is None:
                        continue
                    if g.is_leaf_fault(fa):
                        leaf_faults.append(fa)
                    else:
                        leaf_faults.extend(g.get_all_leaf_causes(fa.id))

            elif etype == 'se':
                se = g.ses[eid]
                for fid in self._collect_se_faults(se):
                    fa = g.faults.get(fid)
                    if fa is None:
                        continue
                    if g.is_leaf_fault(fa):
                        leaf_faults.append(fa)
                    else:
                        leaf_faults.extend(g.get_all_leaf_causes(fa.id))

            elif etype == 'char':
                # Characteristic: find the owning SE, return all its rows
                char = g.chars[eid]
                for se in g.ses.values():
                    if char.id in se.char_ids:
                        for fid in self._collect_se_faults(se):
                            fa = g.faults.get(fid)
                            if fa is None:
                                continue
                            if g.is_leaf_fault(fa):
                                leaf_faults.append(fa)
                            else:
                                leaf_faults.extend(g.get_all_leaf_causes(fa.id))

        # Deduplicate preserving order
        seen_ids: set[str] = set()
        unique = []
        for lf in leaf_faults:
            if lf.id not in seen_ids:
                seen_ids.add(lf.id)
                unique.append(lf)

        return [self._assemble_row(lf) for lf in unique]

    def _collect_se_faults(self, se) -> list[str]:
        """Collect all fault IDs reachable from an SE's functions and child SEs."""
        ids: list[str] = []
        for fn_id in se.function_ids:
            fn = self.graph.funcs.get(fn_id)
            if fn:
                ids.extend(fn.fault_ids)
        for child_id in se.child_se_ids:
            child = self.graph.ses.get(child_id)
            if child:
                ids.extend(self._collect_se_faults(child))
        return ids

    # ── Row assembly ──────────────────────────────────────────────────────

    def _assemble_row(self, leaf: FaultNode) -> PFMEARow:
        g = self.graph
        row = PFMEARow()

        # ── Cause ──────────────────────────────────────────────────────
        row.no            = leaf.short_name
        row.cause_id      = leaf.short_name
        row.failure_cause = leaf.name
        row.fault_annotation = leaf.annotation
        row.c             = leaf.classification   # C column from FM-CLASSIFICATION

        # ── O / D / AP / actions from task-set ────────────────────────
        ts = leaf.task_set
        if ts:
            row.o = ts.o
            row.d = ts.d
            row.ap = ts.ap

            row.prevention_actions = g.resolve_actions(ts.prevention_ids)
            row.detection_actions  = g.resolve_actions(ts.detection_ids)

            row.failure_prevention = '; '.join(a.name for a in row.prevention_actions)
            row.failure_detection  = '; '.join(a.name for a in row.detection_actions)

            # Actions R:/D: column — any action (prevention or detection) that
            # carries a responsible person or due date from the XML
            row.actions_rd = [
                a for a in row.prevention_actions + row.detection_actions
                if a.responsible or a.due_date
            ]

        # ── Failure mode (parent fault) ────────────────────────────────
        mode_fault = g.get_failure_mode_fault(leaf.id)
        if mode_fault:
            row.failure_mode    = mode_fault.name
            row.failure_mode_id = mode_fault.short_name
            if mode_fault.s:
                row.s = mode_fault.s

        # ── Failure effect (top fault) ─────────────────────────────────
        effect_fault = g.get_effect_fault(leaf.id)
        if effect_fault:
            row.failure_effects   = effect_fault.name
            row.effect_id         = effect_fault.short_name
            row.effect_annotation = effect_fault.annotation
            if effect_fault.s:
                row.s = effect_fault.s

        # S fallback: 2-level chains where the leaf fault carries S directly
        if not row.s and leaf.s:
            row.s = leaf.s

        # ── Actor (immediate sub-SE owning the cause function) ─────────
        actor_se = g.get_actor_se(leaf.id)
        if actor_se:
            row.actor    = actor_se.name
            row.actor_id = actor_se.short_name

        # ── Cause function ─────────────────────────────────────────────
        func_id = g.fault_to_func.get(leaf.id)
        if func_id:
            cause_fn = g.funcs.get(func_id)
            if cause_fn:
                row.cause_function    = cause_fn.name
                row.cause_function_id = cause_fn.short_name

        # ── Process station ────────────────────────────────────────────
        proc_se = g.get_process_se(leaf.id)
        if proc_se:
            row.component_or_process = proc_se.name
            row.process_se_id        = proc_se.short_name

            proc_func = g.get_process_function(proc_se)
            if proc_func:
                row.function    = proc_func.name
                row.function_id = proc_func.short_name

            # Characteristics linked to this process station
            row.characteristics = [
                g.chars[cid]
                for cid in proc_se.char_ids
                if cid in g.chars
            ]

        return row

    # ── Display ────────────────────────────────────────────────────────────

    @staticmethod
    def format_row(row: PFMEARow, index: int = 0) -> str:
        W = 74
        sep  = '─' * W
        sep2 = '┄' * W

        def f(label: str, value: str) -> str:
            return _fmt(label, value, W)

        lines = [
            sep,
            f"  Result #{index + 1}   ·   Reference ID: {row.no}",
            sep,
            "  ── PROCESS ──",
            f("  Component / Process ", row.component_or_process),
            f("  Function            ", row.function),
            sep2,
            "  ── FAILURE CHAIN ──",
            f("  Failure Effects     ", row.failure_effects),
        ]
        if row.effect_annotation:
            lines.append(f("  Effect Note         ", row.effect_annotation))
        lines += [
            f("  Failure Mode        ", row.failure_mode),
            f("  C                   ", row.c),
        ]
        lines.append(sep2)
        lines.append("  ── CAUSE ──")
        if row.actor:
            lines.append(f("  Actor               ", row.actor))
        if row.cause_function:
            lines.append(f("  Cause Function      ", row.cause_function))
        lines.append(f("  Failure Cause       ", row.failure_cause))
        if row.fault_annotation:
            lines.append(f("  Cause Note          ", row.fault_annotation))
        lines.append(sep2)
        lines.append("  ── CONTROLS ──")

        # Prevention actions with state
        if row.prevention_actions:
            for i, a in enumerate(row.prevention_actions):
                label = "  Prevention         " if i == 0 else "                     "
                state = f"  [{a.state}]" if a.state else ""
                lines.append(_fmt(label, f"{a.name}{state}", W))
        else:
            lines.append(f("  Prevention          ", "—"))

        # Detection actions with state
        if row.detection_actions:
            for i, a in enumerate(row.detection_actions):
                label = "  Detection          " if i == 0 else "                     "
                state = f"  [{a.state}]" if a.state else ""
                lines.append(_fmt(label, f"{a.name}{state}", W))
        else:
            lines.append(f("  Detection           ", "—"))

        lines.append(sep2)
        lines.append("  ── RISK ──")
        lines.append(
            f"  S = {row.s or '—':<4}  O = {row.o or '—':<4}  "
            f"D = {row.d or '—':<4}  AP = {row.ap or '—'}"
        )
        if row.actions:
            lines.append(f("  Open Actions        ", row.actions))

        # Characteristics
        if row.characteristics:
            lines.append(sep2)
            lines.append("  ── CHARACTERISTICS (Process Station) ──")
            for ch in row.characteristics:
                label = f"  [{ch.category or 'char'}]"
                detail = ch.name + (f"  →  {ch.value}" if ch.value else "")
                lines.append(f("  " + f"{ch.short_name:<12}", detail))

        # ID cross-reference block
        lines += [
            sep2,
            "  ── ID CROSS-REFERENCE ──",
            f"  Cause fault ID      : {row.cause_id}",
            f"  Cause function ID   : {row.cause_function_id}",
            f"  Actor SE ID         : {row.actor_id}",
            f"  Failure mode ID     : {row.failure_mode_id}",
            f"  Effect ID           : {row.effect_id}",
            f"  Process SE ID       : {row.process_se_id}",
            f"  Process function ID : {row.function_id}",
            sep,
        ]
        return '\n'.join(l for l in lines)

    def print_row(self, row: PFMEARow, index: int = 0) -> None:
        print(self.format_row(row, index))

    def print_results(self, rows, match_summary=None):
        if not rows:
            print('\n  [No matching rows found]\n')
            return
        if match_summary:
            print(f'\n  Matched {len(match_summary)} node(s):')
            for m in match_summary:
                print(f'    \u25b8 {m}')
            print()
        print(f'\n  Found {len(rows)} row(s):\n')
        for i, row in enumerate(rows):
            self.print_row(row, index=i)
            print()


# ── Formatting helper ─────────────────────────────────────────────────────────

def _fmt(label: str, value: str, width: int) -> str:
    if not value:
        return f"{label} : —"
    indent   = ' ' * (len(label) + 3)
    avail    = width - len(indent)
    if avail < 10:
        avail = 40
    if len(value) <= avail:
        return f"{label} : {value}"
    words     = value.split()
    lines_out = []
    current: list[str] = []
    cur_len   = 0
    for word in words:
        if cur_len + len(word) + 1 > avail and current:
            lines_out.append(' '.join(current))
            current  = [word]
            cur_len  = len(word)
        else:
            current.append(word)
            cur_len += len(word) + 1
    if current:
        lines_out.append(' '.join(current))
    return f"{label} : {lines_out[0]}\n" + '\n'.join(
        f"{indent}{l}" for l in lines_out[1:]
    )
