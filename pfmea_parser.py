"""
pfmea_parser.py
───────────────
Parses an MSR-FMEA XML file (IQ-FMEA / AIAG-VDA format) into a queryable
in-memory graph. (Monitoring and System Response-Failure Mode and Effects Analysis)

Node types
──────────
  FaultNode            — FM-FAULT
  FunctionNode         — FM-FUNCTION
  StructureElementNode — FM-STRUCTURE-ELEMENT
  ActionNode           — FM-ACTION
  CharacteristicNode   — FM-CHARACTERISTIC

Cross-reference maps
────────────────────
  fault_parent[fault_id]     → parent fault id (that has this in FM-CAUSES)
  fault_to_func[fault_id]    → function id whose FM-FAULT-REFS contains this
  func_to_se[func_id]        → SE id whose FM-SE-FUNCTIONS contains this
  se_parent[se_id]           → parent SE id (via FM-SE-DECOMPOSITION)
  char_by_id[char_id]        → CharacteristicNode
"""

from __future__ import annotations
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional


# ── Data classes ──────────────────────────────────────────────────────────────

@dataclass
class ActionDetail:
    id: str
    short_name: str
    name: str
    category: str        # "FM-ACTION-OCCURRENCE" | "FM-ACTION-DETECT"
    state: str           # e.g. "finished"
    responsible: str = ""   # R: person name (from direct TEAM-MEMBER-REF)
    due_date: str    = ""   # D: due date formatted as M/D/YYYY
    completed: str   = ""   # completion date from FM-HISTORY-STATES


@dataclass
class TaskSet:
    o: str = ""
    d: str = ""
    ap: str = ""
    prevention_ids: list[str] = field(default_factory=list)
    detection_ids:  list[str] = field(default_factory=list)


@dataclass
class FaultNode:
    id: str
    short_name: str
    name: str
    s: str = ""
    cause_ids: list[str]        = field(default_factory=list)
    task_set: Optional[TaskSet] = None
    annotation: str             = ""
    classification: str         = ""   # decoded C-column value if present


@dataclass
class FunctionNode:
    id: str
    short_name: str
    name: str
    fault_ids: list[str] = field(default_factory=list)


@dataclass
class StructureElementNode:
    id: str
    short_name: str
    name: str
    function_ids:  list[str] = field(default_factory=list)
    child_se_ids:  list[str] = field(default_factory=list)
    char_ids:      list[str] = field(default_factory=list)


@dataclass
class ActionNode:
    id: str
    short_name: str
    name: str
    category: str
    state: str       = ""
    responsible: str = ""   # name from direct TEAM-MEMBER-REF
    due_date: str    = ""   # M/D/YYYY from direct FM-TASK-SCHEDULE
    completed: str   = ""   # M/D/YYYY from FM-HISTORY-STATES finishedHistoryInfo=TRUE


@dataclass
class CharacteristicNode:
    id: str
    short_name: str
    name: str
    category: str = ""
    value: str    = ""


# ── AP value map ─────────────────────────────────────────────────────────────

_AP_MAP = {
    "actionPriorityLow":    "L",
    "actionPriorityMedium": "M",
    "actionPriorityHigh":   "H",
    "actionPriorityNone":   "N",
}


# ── Date formatter ────────────────────────────────────────────────────────────

def _fmt_date(iso: str) -> str:
    """Convert ISO-8601 timestamp to M/D/YYYY, e.g. '2025-11-07T…' → '11/7/2025'."""
    if not iso:
        return ""
    try:
        from datetime import datetime
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        return f"{dt.month}/{dt.day}/{dt.year}"
    except Exception:
        return iso[:10]


# ── Team-member name lookup helper ────────────────────────────────────────────

def _build_team_index(root: ET.Element) -> dict[str, str]:
    """Return {team_member_id: 'Lastname, Firstname'} from FM-HEAD."""
    index: dict[str, str] = {}
    for tm in root.findall(".//TEAM-MEMBER"):
        tid  = tm.get("ID", "")
        ln   = tm.find('LONG-NAME/L-4[@L="EN"]') or tm.find("LONG-NAME/L-4")
        sn   = tm.find("SHORT-NAME")
        last  = (ln.text  or "").strip() if ln  is not None else ""
        first = (sn.text  or "").strip() if sn  is not None else ""
        if last and first:
            index[tid] = f"{last}, {first}"
        else:
            index[tid] = last or first
    return index




class PFMEAGraph:
    def __init__(self):
        self.faults:  dict[str, FaultNode]            = {}
        self.funcs:   dict[str, FunctionNode]         = {}
        self.ses:     dict[str, StructureElementNode] = {}
        self.actions: dict[str, ActionNode]           = {}
        self.chars:   dict[str, CharacteristicNode]   = {}

        # SHORT-NAME → list[(entity_type, id)]
        self.sn_index: dict[str, list[tuple[str, str]]] = {}

        # Reverse maps
        self.fault_parent:  dict[str, str] = {}
        self.fault_to_func: dict[str, str] = {}
        self.func_to_se:    dict[str, str] = {}
        self.se_parent:     dict[str, str] = {}

        # Palette rows for decoding FM-CLASSIFICATION
        self._palette_rows: dict[str, str] = {}

    @classmethod
    def load(cls, xml_path: str | Path) -> "PFMEAGraph":
        g = cls()
        tree = ET.parse(str(xml_path))
        root = tree.getroot()
        g._team_index = _build_team_index(root)
        g._parse_palette_rows(root)
        g._parse_actions(root)
        g._parse_characteristics(root)
        g._parse_faults(root)
        g._parse_functions(root)
        g._parse_structure_elements(root)
        g._build_reverse_maps()
        return g

    # ── Internal parsers ──────────────────────────────────────────────────

    def _parse_palette_rows(self, root: ET.Element) -> None:
        for row in root.findall('.//FM-PALETTE-ROW'):
            rid = row.get('ID', '')
            name = _longname(row)
            abbr = _text(row, './/SD[@GID="abbreviation"]')
            self._palette_rows[rid] = abbr or name

    def _parse_actions(self, root: ET.Element) -> None:
        team = getattr(self, "_team_index", {})
        for a in root.findall('FM-ACTIONS/FM-ACTION'):
            # Responsible person: direct TEAM-MEMBER-REF (not inside FM-HISTORY-STATES)
            resp_el = a.find("TEAM-MEMBER-REF")
            responsible = ""
            if resp_el is not None:
                responsible = team.get(resp_el.get("ID-REF", ""), "")

            # Due date: direct FM-TASK-SCHEDULE (not inside FM-HISTORY-STATES)
            sched_el = a.find("FM-TASK-SCHEDULE/DATE-1")
            due_date = _fmt_date(sched_el.text.strip() if sched_el is not None and sched_el.text else "")

            # Completed date: FM-HISTORY-STATES entry where finishedHistoryInfo=TRUE
            completed = ""
            for hs in a.findall("FM-HISTORY-STATES/FM-HISTORY-STATE"):
                mv = hs.find('.//MISC-VALUE[@FIELD-NAME="finishedHistoryInfo"]')
                if mv is not None and (mv.text or "").strip().upper() == "TRUE":
                    d = hs.find("FM-TASK-SCHEDULE/DATE-1")
                    if d is not None and d.text:
                        completed = _fmt_date(d.text.strip())
                    break

            node = ActionNode(
                id=a.get('ID', ''),
                short_name=_text(a, 'SHORT-NAME'),
                name=_longname(a),
                category=_text(a, 'CATEGORY'),
                state=_text(a, 'FM-ACTION-STATE'),
                responsible=responsible,
                due_date=due_date,
                completed=completed,
            )
            self.actions[node.id] = node
            self._index_sn(node.short_name, 'action', node.id)

    def _parse_characteristics(self, root: ET.Element) -> None:
        for c in root.findall('FM-CHARACTERISTICS/FM-CHARACTERISTIC'):
            value = _text(c, './/L-3')  # PRM value if present
            node = CharacteristicNode(
                id=c.get('ID', ''),
                short_name=_text(c, 'SHORT-NAME'),
                name=_longname(c),
                category=_text(c, 'CATEGORY'),
                value=value,
            )
            self.chars[node.id] = node
            self._index_sn(node.short_name, 'char', node.id)

    def _parse_faults(self, root: ET.Element) -> None:
        for fa in root.findall('FM-FAULTS/FM-FAULT'):
            s_val = _text(fa, 'FM-SIGNIFICANCE/RISK-PRIORITY-FACTOR')

            cause_ids = [
                r.get('ID-REF', '')
                for r in fa.findall('FM-CAUSES/FM-FAULT-REF')
            ]

            # Annotation text
            annotation = ''
            for ann in fa.findall('.//ANNOTATION-TEXT//L-1[@L="EN"]'):
                if ann.text:
                    annotation = _strip_html(ann.text)
                    break
            if not annotation:
                for ann in fa.findall('.//ANNOTATION-TEXT//L-4[@L="EN"]'):
                    if ann.text:
                        annotation = ann.text.strip()
                        break

            # FM-CLASSIFICATION → C column
            cls_ref = fa.find('.//FM-CLASSIFICATION/FM-PALETTE-ROW-REF')
            classification = ''
            if cls_ref is not None:
                rid = cls_ref.get('ID-REF', '')
                classification = self._palette_rows.get(rid, rid)

            task_set = _parse_task_set(fa)

            node = FaultNode(
                id=fa.get('ID', ''),
                short_name=_text(fa, 'SHORT-NAME'),
                name=_longname(fa),
                s=s_val,
                cause_ids=cause_ids,
                task_set=task_set,
                annotation=annotation,
                classification=classification,
            )
            self.faults[node.id] = node
            self._index_sn(node.short_name, 'fault', node.id)

    def _parse_functions(self, root: ET.Element) -> None:
        for fn in root.findall('FM-FUNCTIONS/FM-FUNCTION'):
            fault_ids = [
                r.get('ID-REF', '')
                for r in fn.findall('FM-FAULT-REFS/FM-FAULT-REF')
            ]
            node = FunctionNode(
                id=fn.get('ID', ''),
                short_name=_text(fn, 'SHORT-NAME'),
                name=_longname(fn),
                fault_ids=fault_ids,
            )
            self.funcs[node.id] = node
            self._index_sn(node.short_name, 'func', node.id)

    def _parse_structure_elements(self, root: ET.Element) -> None:
        for se in root.findall('FM-STRUCTURE-ELEMENTS/FM-STRUCTURE-ELEMENT'):
            func_ids = [
                r.get('ID-REF', '')
                for r in se.findall('FM-SE-FUNCTIONS/FM-FUNCTION-REF')
            ]
            child_ids = [
                r.get('ID-REF', '')
                for r in se.findall('FM-SE-DECOMPOSITION/FM-STRUCTURE-ELEMENT-REF')
            ]
            char_ids = [
                r.get('ID-REF', '')
                for r in se.findall('FM-SE-CHARACTERISTICS/FM-CHARACTERISTIC-REF')
            ]
            node = StructureElementNode(
                id=se.get('ID', ''),
                short_name=_text(se, 'SHORT-NAME'),
                name=_longname(se),
                function_ids=func_ids,
                child_se_ids=child_ids,
                char_ids=char_ids,
            )
            self.ses[node.id] = node
            self._index_sn(node.short_name, 'se', node.id)

    def _build_reverse_maps(self) -> None:
        for fa in self.faults.values():
            for cause_id in fa.cause_ids:
                self.fault_parent[cause_id] = fa.id
        for fn in self.funcs.values():
            for fid in fn.fault_ids:
                self.fault_to_func[fid] = fn.id
        for se in self.ses.values():
            for fid in se.function_ids:
                self.func_to_se[fid] = se.id
            for cid in se.child_se_ids:
                self.se_parent[cid] = se.id

    def _index_sn(self, sn: str, etype: str, eid: str) -> None:
        if sn not in self.sn_index:
            self.sn_index[sn] = []
        self.sn_index[sn].append((etype, eid))

    # ── Graph helpers ─────────────────────────────────────────────────────

    def is_leaf_fault(self, fault: FaultNode) -> bool:
        return fault.task_set is not None

    def get_effect_fault(self, fault_id: str) -> Optional[FaultNode]:
        """Walk up FM-CAUSES chain to the top-level effect fault.
        Returns None if the fault has no parent (2-level chain edge case)."""
        if fault_id not in self.fault_parent:
            return None  # no chain above — fault is a standalone cause
        visited: set[str] = set()
        current = fault_id
        while current in self.fault_parent:
            if current in visited:
                break
            visited.add(current)
            current = self.fault_parent[current]
        return self.faults.get(current)

    def get_failure_mode_fault(self, leaf_fault_id: str) -> Optional[FaultNode]:
        parent_id = self.fault_parent.get(leaf_fault_id)
        return self.faults.get(parent_id) if parent_id else None

    def get_all_leaf_causes(self, fault_id: str) -> list[FaultNode]:
        result: list[FaultNode] = []
        visited: set[str] = set()
        self._collect_leaves(fault_id, result, visited)
        return result

    def _collect_leaves(self, fault_id: str, result: list, visited: set) -> None:
        if fault_id in visited:
            return
        visited.add(fault_id)
        fault = self.faults.get(fault_id)
        if fault is None:
            return
        if self.is_leaf_fault(fault):
            result.append(fault)
        else:
            for child_id in fault.cause_ids:
                self._collect_leaves(child_id, result, visited)

    def get_actor_se(self, leaf_fault_id: str) -> Optional[StructureElementNode]:
        """Return the immediate (actor-level) SE that owns the cause function."""
        func_id = self.fault_to_func.get(leaf_fault_id)
        if func_id is None:
            return None
        se_id = self.func_to_se.get(func_id)
        return self.ses.get(se_id) if se_id else None

    def get_process_se(self, leaf_fault_id: str) -> Optional[StructureElementNode]:
        """Return the top-level process station SE."""
        func_id = self.fault_to_func.get(leaf_fault_id)
        if func_id is None:
            return None
        se_id = self.func_to_se.get(func_id)
        if se_id is None:
            return None
        current = se_id
        while current in self.se_parent:
            parent_id = self.se_parent[current]
            parent_se = self.ses.get(parent_id)
            if parent_se is None:
                break
            if parent_se.function_ids:
                return parent_se
            current = parent_id
        return self.ses.get(current)

    def get_process_function(self, process_se: StructureElementNode) -> Optional[FunctionNode]:
        for fid in process_se.function_ids:
            fn = self.funcs.get(fid)
            if fn is not None:
                return fn
        return None

    def resolve_actions(self, action_ids: list[str]) -> list[ActionDetail]:
        result = []
        for aid in action_ids:
            node = self.actions.get(aid)
            if node:
                result.append(ActionDetail(
                    id=node.id,
                    short_name=node.short_name,
                    name=node.name,
                    category=node.category,
                    state=node.state,
                    responsible=node.responsible,
                    due_date=node.due_date,
                    completed=node.completed,
                ))
        return result

    def stats(self) -> dict:
        return {
            'faults':              len(self.faults),
            'functions':           len(self.funcs),
            'structure_elements':  len(self.ses),
            'actions':             len(self.actions),
            'characteristics':     len(self.chars),
            'unique_short_names':  len(self.sn_index),
        }

    # ── Graph export ──────────────────────────────────────────────────────────

    def _se_depth(self, se_id: str) -> int:
        """Depth of an SE in the hierarchy: 0 = root, 1 = station, 2 = actor."""
        depth = 0
        current = se_id
        while current in self.se_parent:
            depth += 1
            current = self.se_parent[current]
        return depth

    def _fault_type(self, fault: FaultNode) -> str:
        """Classify a fault as effect / mode / leaf / orphan_leaf.

        Logic
        ─────
          leaf          has TaskSet  AND  has a fault_parent entry
          orphan_leaf   has TaskSet  AND  no fault_parent entry (19 in this XML)
          effect        no TaskSet   AND  no fault_parent entry  (top of chain)
          mode          no TaskSet   AND  has a fault_parent entry
        """
        is_leaf    = self.is_leaf_fault(fault)
        has_parent = fault.id in self.fault_parent
        if is_leaf and     has_parent: return "leaf"
        if is_leaf and not has_parent: return "orphan_leaf"
        if not is_leaf and not has_parent: return "effect"
        return "mode"

    def to_dict(self) -> dict:
        """Return the full graph as a plain Python dict.

        Structure
        ─────────
          {
            "generator":  "pfmea_parser",
            "node_count": N,
            "edge_count": M,
            "nodes": [ {id, label, name, type, ...attrs} ... ],
            "edges": [ {id, source, target, relation}     ... ],
          }

        Node types
          se  ·  function  ·  fault  ·  action  ·  characteristic

        Edge relations
          se_decomposition   parent_SE  → child_SE
          has_function       SE         → function
          has_characteristic SE         → characteristic
          fault_cause        fault      → cause_fault     (FM-CAUSES direction, top→down)
          fault_owner        function   → fault           (FM-FAULT-REFS)
          prevention_action  leaf_fault → prevention_action
          detection_action   leaf_fault → detection_action
        """
        nodes: list[dict] = []
        edges: list[dict] = []
        _ctr  = [0]

        def _eid() -> str:
            _ctr[0] += 1
            return f"e{_ctr[0]}"

        _SE_LABEL = {0: "root", 1: "station", 2: "actor"}

        # ── Nodes ────────────────────────────────────────────────────────
        # node_class = combined type+subtype key used by the Cytoscape
        # vizmap style for discrete colour / shape / size mappings.
        for se in self.ses.values():
            se_type = _SE_LABEL.get(self._se_depth(se.id), "deep")
            nodes.append({
                "id":         se.id,
                "label":      se.short_name,
                "name":       se.name,
                "type":       "se",
                "se_type":    se_type,
                "node_class": f"se_{se_type}",
            })

        for fn in self.funcs.values():
            nodes.append({
                "id":         fn.id,
                "label":      fn.short_name,
                "name":       fn.name,
                "type":       "function",
                "node_class": "function",
            })

        for fa in self.faults.values():
            fault_type = self._fault_type(fa)
            n: dict = {
                "id":             fa.id,
                "label":          fa.short_name,
                "name":           fa.name,
                "type":           "fault",
                "fault_type":     fault_type,
                "node_class":     f"fault_{fault_type}",
                "s":              fa.s,
                "annotation":     fa.annotation,
                "classification": fa.classification,
            }
            if fa.task_set:
                n["o"]  = fa.task_set.o
                n["d"]  = fa.task_set.d
                n["ap"] = fa.task_set.ap
            nodes.append(n)

        for ac in self.actions.values():
            if "OCCURRENCE" in ac.category:
                ac_class = "action_prevention"
            elif "DETECT" in ac.category:
                ac_class = "action_detection"
            else:
                ac_class = "action_other"
            nodes.append({
                "id":          ac.id,
                "label":       ac.short_name,
                "name":        ac.name,
                "type":        "action",
                "action_type": ac.category,
                "node_class":  ac_class,
                "state":       ac.state,
                "responsible": ac.responsible,
                "due_date":    ac.due_date,
                "completed":   ac.completed,
            })

        for ch in self.chars.values():
            nodes.append({
                "id":         ch.id,
                "label":      ch.short_name,
                "name":       ch.name,
                "type":       "characteristic",
                "node_class": "characteristic",
                "category":   ch.category,
                "value":      ch.value,
            })

        # ── Edges ────────────────────────────────────────────────────────
        for se in self.ses.values():
            for child_id in se.child_se_ids:
                edges.append({"id": _eid(), "source": se.id,
                               "target": child_id, "relation": "se_decomposition"})
            for fn_id in se.function_ids:
                edges.append({"id": _eid(), "source": se.id,
                               "target": fn_id, "relation": "has_function"})
            for cid in se.char_ids:
                edges.append({"id": _eid(), "source": se.id,
                               "target": cid, "relation": "has_characteristic"})

        for fa in self.faults.values():
            for cause_id in fa.cause_ids:
                edges.append({"id": _eid(), "source": fa.id,
                               "target": cause_id, "relation": "fault_cause"})
            if fa.task_set:
                for aid in fa.task_set.prevention_ids:
                    edges.append({"id": _eid(), "source": fa.id,
                                   "target": aid, "relation": "prevention_action"})
                for aid in fa.task_set.detection_ids:
                    edges.append({"id": _eid(), "source": fa.id,
                                   "target": aid, "relation": "detection_action"})

        for fn in self.funcs.values():
            for fid in fn.fault_ids:
                edges.append({"id": _eid(), "source": fn.id,
                               "target": fid, "relation": "fault_owner"})

        return {
            "generator":  "pfmea_parser",
            "node_count": len(nodes),
            "edge_count": len(edges),
            "nodes":      nodes,
            "edges":      edges,
        }

    def to_cytoscape_json(self) -> dict:
        """Return a Cytoscape.js-compatible JSON dict.

        Importable directly into Cytoscape desktop via:
            File → Import → Network from File  (select .json)

        The returned dict includes a ``style`` array that colour-codes
        nodes by type / fault_type, sizes fault nodes by O rating, and
        highlights H/M AP priority with border colours.  Apply the style
        in Cytoscape via:
            Style panel → Options (⚙) → Import Style from File
        (use the ``style`` array extracted from this file, or just open
        the whole file — Cytoscape applies the embedded style automatically
        when the network is imported).
        """
        raw = self.to_dict()

        cy_nodes = [{"data": n} for n in raw["nodes"]]
        cy_edges = [
            {"data": {"id": e["id"], "source": e["source"],
                      "target": e["target"], "interaction": e["relation"]}}
            for e in raw["edges"]
        ]

        style = [
            # ── Global defaults ───────────────────────────────────────
            {"selector": "node",
             "style": {"label": "data(label)", "font-size": 9,
                       "text-valign": "center", "color": "#ffffff",
                       "border-width": 1, "border-color": "#333333",
                       "width": 28, "height": 28}},
            {"selector": "edge",
             "style": {"width": 1, "line-color": "#aaaaaa",
                       "target-arrow-color": "#aaaaaa",
                       "target-arrow-shape": "triangle",
                       "curve-style": "bezier", "opacity": 0.65}},

            # ── SE nodes ──────────────────────────────────────────────
            {"selector": "node[type = 'se'][se_type = 'root']",
             "style": {"background-color": "#1F3864", "shape": "hexagon",
                       "width": 44, "height": 44}},
            {"selector": "node[type = 'se'][se_type = 'station']",
             "style": {"background-color": "#2E75B6", "shape": "rectangle",
                       "width": 36, "height": 36}},
            {"selector": "node[type = 'se'][se_type = 'actor']",
             "style": {"background-color": "#5B9BD5", "shape": "rectangle",
                       "width": 26, "height": 26}},

            # ── Function nodes ────────────────────────────────────────
            {"selector": "node[type = 'function']",
             "style": {"background-color": "#1D9E75", "shape": "ellipse",
                       "width": 22, "height": 22}},

            # ── Fault nodes ───────────────────────────────────────────
            {"selector": "node[type = 'fault'][fault_type = 'effect']",
             "style": {"background-color": "#C00000", "shape": "diamond",
                       "width": 38, "height": 38}},
            {"selector": "node[type = 'fault'][fault_type = 'mode']",
             "style": {"background-color": "#D85A30", "shape": "diamond",
                       "width": 28, "height": 28}},
            {"selector": "node[type = 'fault'][fault_type = 'leaf']",
             "style": {"background-color": "#E8916E", "shape": "diamond",
                       "width": 20, "height": 20}},
            {"selector": "node[type = 'fault'][fault_type = 'orphan_leaf']",
             "style": {"background-color": "#E8916E", "shape": "diamond",
                       "width": 20, "height": 20,
                       "border-color": "#C00000", "border-width": 2.5}},

            # ── AP priority borders on leaf faults ────────────────────
            {"selector": "node[type = 'fault'][ap = 'H']",
             "style": {"border-color": "#FF0000", "border-width": 3}},
            {"selector": "node[type = 'fault'][ap = 'M']",
             "style": {"border-color": "#FFA500", "border-width": 2}},

            # ── Action nodes ──────────────────────────────────────────
            {"selector": "node[type = 'action'][action_type = 'FM-ACTION-OCCURRENCE']",
             "style": {"background-color": "#BA7517", "shape": "round-rectangle",
                       "width": 20, "height": 20}},
            {"selector": "node[type = 'action'][action_type = 'FM-ACTION-DETECT']",
             "style": {"background-color": "#F2C668", "shape": "round-rectangle",
                       "width": 20, "height": 20, "color": "#333333"}},

            # ── Characteristic nodes ──────────────────────────────────
            {"selector": "node[type = 'characteristic']",
             "style": {"background-color": "#639922", "shape": "triangle",
                       "width": 22, "height": 22}},

            # ── Edge colours by relation ──────────────────────────────
            {"selector": "edge[interaction = 'se_decomposition']",
             "style": {"line-color": "#2E75B6", "target-arrow-color": "#2E75B6",
                       "width": 1.5}},
            {"selector": "edge[interaction = 'has_function']",
             "style": {"line-color": "#1D9E75", "target-arrow-color": "#1D9E75",
                       "line-style": "dashed", "width": 1}},
            {"selector": "edge[interaction = 'has_characteristic']",
             "style": {"line-color": "#639922", "target-arrow-color": "#639922",
                       "line-style": "dashed", "width": 1}},
            {"selector": "edge[interaction = 'fault_cause']",
             "style": {"line-color": "#D85A30", "target-arrow-color": "#D85A30",
                       "width": 1.5}},
            {"selector": "edge[interaction = 'fault_owner']",
             "style": {"line-color": "#1D9E75", "target-arrow-color": "#1D9E75",
                       "line-style": "dotted", "width": 1}},
            {"selector": "edge[interaction = 'prevention_action']",
             "style": {"line-color": "#BA7517", "target-arrow-color": "#BA7517",
                       "width": 1}},
            {"selector": "edge[interaction = 'detection_action']",
             "style": {"line-color": "#F2C668", "target-arrow-color": "#F2C668",
                       "width": 1}},
        ]

        return {
            "format_version": "1.0",
            "generated_by":   "pfmea_parser",
            "elements": {
                "nodes": cy_nodes,
                "edges": cy_edges,
            },
            "style": style,
        }

    def export_graph(self, output_path: str | Path,
                     fmt: str = "cytoscape") -> dict:
        """Write the graph to a JSON file; return a summary dict.

        Parameters
        ──────────
        output_path : destination file path
        fmt         : "cytoscape" (default) — Cytoscape.js JSON, importable
                                              directly into Cytoscape desktop
                      "raw"                 — plain nodes/edges dict for
                                              custom processing or NetworkX

        Returns
        ───────
        {"path": str, "format": str, "nodes": int, "edges": int, "size_kb": int}
        """
        import json
        output_path = Path(output_path)
        data = self.to_cytoscape_json() if fmt == "cytoscape" else self.to_dict()
        with open(output_path, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        size_kb = output_path.stat().st_size // 1024
        if fmt == "cytoscape":
            n_nodes = len(data["elements"]["nodes"])
            n_edges = len(data["elements"]["edges"])
        else:
            n_nodes = data["node_count"]
            n_edges = data["edge_count"]
        return {
            "path":    str(output_path),
            "format":  fmt,
            "nodes":   n_nodes,
            "edges":   n_edges,
            "size_kb": size_kb,
        }

    def export_cytoscape_style(self, output_path: str | Path) -> dict:
        """Write a Cytoscape 3.x vizmap XML style file.

        Import into Cytoscape desktop via:
            File → Import → Styles from File → select the .xml

        The style file uses the ``node_class`` attribute (present in the
        JSON produced by ``export_graph()``) to drive every discrete
        colour / shape / size mapping, so the two files are designed to
        be used together.

        node_class values and what they map to
        ───────────────────────────────────────
          se_root            dark navy hexagon  44 px
          se_station         blue rectangle     36 px
          se_actor           light-blue rect    26 px
          function           teal ellipse       22 px
          fault_effect       deep-red diamond   38 px
          fault_mode         coral diamond      28 px
          fault_leaf         light-coral diamond 20 px
          fault_orphan_leaf  same + red border  20 px
          action_prevention  amber rounded-rect 20 px
          action_detection   yellow rounded-rect 20 px
          characteristic     green triangle     22 px

        Returns
        ───────
        {"path": str, "size_kb": int}
        """
        import xml.etree.ElementTree as ET
        from datetime import date

        output_path = Path(output_path)

        # ── Lookup tables ─────────────────────────────────────────────────
        NODE_COLORS = {
            "se_root":            "#1F3864",
            "se_station":         "#2E75B6",
            "se_actor":           "#5B9BD5",
            "function":           "#1D9E75",
            "fault_effect":       "#C00000",
            "fault_mode":         "#D85A30",
            "fault_leaf":         "#E8916E",
            "fault_orphan_leaf":  "#E8916E",
            "action_prevention":  "#BA7517",
            "action_detection":   "#F2C668",
            "characteristic":     "#639922",
        }
        NODE_SHAPES = {
            "se_root":            "HEXAGON",
            "se_station":         "RECTANGLE",
            "se_actor":           "RECTANGLE",
            "function":           "ELLIPSE",
            "fault_effect":       "DIAMOND",
            "fault_mode":         "DIAMOND",
            "fault_leaf":         "DIAMOND",
            "fault_orphan_leaf":  "DIAMOND",
            "action_prevention":  "ROUND_RECTANGLE",
            "action_detection":   "ROUND_RECTANGLE",
            "characteristic":     "TRIANGLE",
        }
        NODE_SIZES = {
            "se_root":            "44.0",
            "se_station":         "36.0",
            "se_actor":           "26.0",
            "function":           "22.0",
            "fault_effect":       "38.0",
            "fault_mode":         "28.0",
            "fault_leaf":         "20.0",
            "fault_orphan_leaf":  "20.0",
            "action_prevention":  "20.0",
            "action_detection":   "20.0",
            "characteristic":     "22.0",
        }
        NODE_BORDER_COLORS = {
            "se_root":           "#0D1F3C",
            "fault_orphan_leaf": "#C00000",
        }
        NODE_BORDER_WIDTHS = {
            "se_root":           "2.0",
            "fault_orphan_leaf": "2.5",
        }
        EDGE_COLORS = {
            "se_decomposition":   "#2E75B6",
            "has_function":       "#1D9E75",
            "has_characteristic": "#639922",
            "fault_cause":        "#D85A30",
            "fault_owner":        "#1D9E75",
            "prevention_action":  "#BA7517",
            "detection_action":   "#F2C668",
        }
        EDGE_WIDTHS = {
            "se_decomposition": "1.5",
            "fault_cause":      "1.5",
        }
        EDGE_LINE_TYPES = {
            "has_function":       "LONG_DASH",
            "has_characteristic": "LONG_DASH",
            "fault_owner":        "EQUAL_DASH",
        }

        # ── XML helpers ───────────────────────────────────────────────────
        def _discrete(parent: ET.Element, prop: str, default: str,
                      attr: str, table: dict) -> None:
            vp = ET.SubElement(parent, "visualProperty",
                               {"name": prop, "default": default})
            dm = ET.SubElement(vp, "discreteMapping",
                               {"attributeName": attr, "attributeType": "string"})
            for k, v in table.items():
                ET.SubElement(dm, "discreteMappingEntry",
                              {"attributeValue": k, "value": v})

        def _passthrough(parent: ET.Element, prop: str,
                         default: str, attr: str) -> None:
            vp = ET.SubElement(parent, "visualProperty",
                               {"name": prop, "default": default})
            ET.SubElement(vp, "passthrough",
                          {"attributeName": attr, "attributeType": "string"})

        def _fixed(parent: ET.Element, prop: str, default: str) -> None:
            ET.SubElement(parent, "visualProperty",
                          {"name": prop, "default": default})

        # ── Build XML tree ────────────────────────────────────────────────
        vizmap = ET.Element("vizmap", {
            "id":              f"VizMap-{date.today().strftime('%Y%m%d')}",
            "documentVersion": "3.0",
        })
        vs = ET.SubElement(vizmap, "visualStyle", {"name": "PFMEA"})

        # Network
        net = ET.SubElement(vs, "network")
        _fixed(net, "NETWORK_BACKGROUND_PAINT", "#FFFFFF")

        # Node
        node_el = ET.SubElement(vs, "node")
        ET.SubElement(node_el, "dependency",
                      {"name": "nodeSizeLocked",             "value": "true"})
        ET.SubElement(node_el, "dependency",
                      {"name": "nodeCustomGraphicsSizeSync", "value": "true"})

        _discrete  (node_el, "NODE_FILL_COLOR",    "#808080", "node_class", NODE_COLORS)
        _discrete  (node_el, "NODE_SHAPE",         "ELLIPSE", "node_class", NODE_SHAPES)
        _discrete  (node_el, "NODE_SIZE",          "28.0",    "node_class", NODE_SIZES)
        _discrete  (node_el, "NODE_BORDER_PAINT",  "#555555", "node_class", NODE_BORDER_COLORS)
        _discrete  (node_el, "NODE_BORDER_WIDTH",  "1.0",     "node_class", NODE_BORDER_WIDTHS)
        _passthrough(node_el, "NODE_LABEL",        "",        "label")
        _fixed     (node_el, "NODE_LABEL_FONT_SIZE",    "9")
        _fixed     (node_el, "NODE_LABEL_COLOR",        "#FFFFFF")
        _fixed     (node_el, "NODE_BORDER_STROKE",      "SOLID")
        _fixed     (node_el, "NODE_BORDER_TRANSPARENCY","255")
        _fixed     (node_el, "NODE_TRANSPARENCY",       "255")

        # Edge
        edge_el = ET.SubElement(vs, "edge")
        ET.SubElement(edge_el, "dependency",
                      {"name": "arrowColorMatchesEdge", "value": "true"})

        _discrete(edge_el, "EDGE_STROKE_UNSELECTED_PAINT", "#AAAAAA",
                  "interaction", EDGE_COLORS)
        _discrete(edge_el, "EDGE_UNSELECTED_PAINT",        "#AAAAAA",
                  "interaction", EDGE_COLORS)
        _discrete(edge_el, "EDGE_WIDTH",                   "1.0",
                  "interaction", EDGE_WIDTHS)
        _discrete(edge_el, "EDGE_LINE_TYPE",               "SOLID",
                  "interaction", EDGE_LINE_TYPES)
        _fixed(edge_el, "EDGE_TARGET_ARROW_SHAPE", "DELTA")
        _fixed(edge_el, "EDGE_SOURCE_ARROW_SHAPE", "NONE")
        _fixed(edge_el, "EDGE_TRANSPARENCY",       "160")
        _fixed(edge_el, "EDGE_LABEL",              "")

        # ── Write ──────────────────────────────────────────────────────────
        tree = ET.ElementTree(vizmap)
        ET.indent(tree, space="  ")
        with open(output_path, "wb") as fh:
            tree.write(fh, encoding="utf-8", xml_declaration=True)

        size_kb = max(1, output_path.stat().st_size // 1024)
        return {"path": str(output_path), "size_kb": size_kb}

    def export_graphml(self, output_path: str | Path) -> dict:
        """Write the graph to a GraphML file.

        GraphML declares every attribute as a typed ``<key>`` element.
        Cytoscape desktop reads those declarations and creates a table
        column for each one, so visual style mappings (e.g. on
        ``node_class``) work immediately after import.

        Import in Cytoscape desktop via:
            File → Import → Network from File → select the .graphml
        Then import the companion style file:
            File → Import → Styles from File → select the .xml

        Returns
        ───────
        {"path": str, "nodes": int, "edges": int, "size_kb": int}
        """
        import xml.etree.ElementTree as ET

        output_path = Path(output_path)

        # ── Attribute key declarations ────────────────────────────────────
        # No XML namespace — Cytoscape's GraphML reader requires plain tags.
        NODE_KEYS = [
            ("k_label",       "label",       "string"),
            ("k_name",        "name",        "string"),
            ("k_type",        "type",        "string"),
            ("k_node_class",  "node_class",  "string"),
            ("k_se_type",     "se_type",     "string"),
            ("k_fault_type",  "fault_type",  "string"),
            ("k_action_type", "action_type", "string"),
            ("k_s",           "s",           "string"),
            ("k_o",           "o",           "string"),
            ("k_d",           "d",           "string"),
            ("k_ap",          "ap",          "string"),
            ("k_state",       "state",       "string"),
            ("k_category",    "category",    "string"),
        ]
        EDGE_KEYS = [
            ("k_interaction", "interaction", "string"),
        ]

        root = ET.Element("graphml")

        for kid, aname, atype in NODE_KEYS:
            ET.SubElement(root, "key", {
                "id": kid, "for": "node",
                "attr.name": aname, "attr.type": atype,
            })
        for kid, aname, atype in EDGE_KEYS:
            ET.SubElement(root, "key", {
                "id": kid, "for": "edge",
                "attr.name": aname, "attr.type": atype,
            })

        graph_el = ET.SubElement(root, "graph", {
            "id": "PFMEA", "edgedefault": "directed",
        })

        raw     = self.to_dict()
        key_map = {aname: kid for kid, aname, _ in NODE_KEYS + EDGE_KEYS}

        # ── Nodes ─────────────────────────────────────────────────────────
        NODE_ATTRS = [a for _, a, _ in NODE_KEYS]
        for n in raw["nodes"]:
            node_el = ET.SubElement(graph_el, "node", {"id": n["id"]})
            for attr in NODE_ATTRS:
                val = n.get(attr)
                if val:
                    d = ET.SubElement(node_el, "data", {"key": key_map[attr]})
                    d.text = str(val)

        # ── Edges ─────────────────────────────────────────────────────────
        for e in raw["edges"]:
            edge_el = ET.SubElement(graph_el, "edge", {
                "id":     e["id"],
                "source": e["source"],
                "target": e["target"],
            })
            d = ET.SubElement(edge_el, "data", {"key": key_map["interaction"]})
            d.text = e["relation"]

        # ── Write ──────────────────────────────────────────────────────────
        tree = ET.ElementTree(root)
        ET.indent(tree, space="  ")
        with open(output_path, "wb") as fh:
            tree.write(fh, encoding="utf-8", xml_declaration=True)

        size_kb = max(1, output_path.stat().st_size // 1024)
        return {
            "path":    str(output_path),
            "nodes":   len(raw["nodes"]),
            "edges":   len(raw["edges"]),
            "size_kb": size_kb,
        }


# ── XML helpers ───────────────────────────────────────────────────────────────

def _text(el: ET.Element, path: str, default: str = '') -> str:
    node = el.find(path)
    return (node.text or '').strip() if node is not None else default


def _longname(el: ET.Element, lang: str = 'EN') -> str:
    name = el.find(f'LONG-NAME/L-4[@L="{lang}"]')
    if name is not None and name.text:
        return name.text.strip()
    name = el.find('LONG-NAME/L-4')
    if name is not None and name.text:
        return name.text.strip()
    return ''


def _parse_task_set(fault_el: ET.Element) -> Optional[TaskSet]:
    task_sets_list = fault_el.findall('FM-TASK-HISTORY/FM-TASK-SETS')
    if not task_sets_list:
        return None
    tset_el = task_sets_list[-1].find('FM-TASK-SET')
    if tset_el is None:
        return None

    det_el = tset_el.find('FM-DETECTION-TASKS')
    occ_el = tset_el.find('FM-OCCURRENCE-TASKS')

    d_val = _text(det_el, 'RISK-PRIORITY-FACTOR') if det_el is not None else ''
    o_val = _text(occ_el, 'RISK-PRIORITY-FACTOR') if occ_el is not None else ''

    ap_raw = ''
    sdg = tset_el.find('.//SD[@GID="actionPriority"]')
    if sdg is not None and sdg.text:
        ap_raw = sdg.text.strip()
    ap_val = _AP_MAP.get(ap_raw, ap_raw)

    prevention_ids = (
        [r.get('ID-REF', '') for r in occ_el.findall('FM-ACTION-REF')]
        if occ_el is not None else []
    )
    detection_ids = (
        [r.get('ID-REF', '') for r in det_el.findall('FM-ACTION-REF')]
        if det_el is not None else []
    )

    return TaskSet(
        o=o_val, d=d_val, ap=ap_val,
        prevention_ids=[i for i in prevention_ids if i],
        detection_ids=[i for i in detection_ids if i],
    )


import re
def _strip_html(text: str) -> str:
    """Strip embedded HTML tags from annotation text."""
    clean = re.sub(r'<[^>]+>', ' ', text)
    clean = re.sub(r'\s+', ' ', clean).strip()
    return clean