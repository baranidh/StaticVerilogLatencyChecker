"""Parses structural Verilog files to extract module connectivity.

Produces a ModuleInfo containing:
  - Port declarations (direction)
  - Wire / reg declarations
  - Always blocks   → sequential assignments  (1-cycle register edges)
  - Assign statements → combinational assignments (0-cycle edges)
  - Module instantiations with port connections

Relies on pyverilog for AST generation and walks the tree defensively
so it can handle minor version differences.
"""

from __future__ import annotations

import io
import os
import sys
import pyverilog.vparser.ast as vast
from pyverilog.vparser.parser import VerilogParser

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple


def _parse_file_direct(filename: str):
    """Parse a Verilog file using pyverilog's pure-Python parser.

    This deliberately bypasses the ``iverilog`` preprocessor so the tool
    works without Icarus Verilog installed.  Files with ``\`include`` or
    ``\`define`` directives are not pre-processed — for typical structural
    RTL this is fine.  If you need macro expansion, install iverilog and
    use the standard ``pyverilog.vparser.parser.parse()`` instead.

    The PLY LALR-table warnings emitted by pyverilog are redirected to
    ``/dev/null`` to keep the tool output clean.
    """
    with open(filename, "r") as fh:
        text = fh.read()

    # Suppress the noisy "Generating LALR tables / shift-reduce conflicts"
    # messages that pyverilog emits on stderr via the PLY library.
    _saved_stderr = sys.stderr
    sys.stderr = open(os.devnull, "w")
    try:
        vparser = VerilogParser()
        ast = vparser.parse(text, debug=0)
    finally:
        sys.stderr.close()
        sys.stderr = _saved_stderr

    return ast


# ---------------------------------------------------------------------------
# Data classes that describe a parsed module
# ---------------------------------------------------------------------------

@dataclass
class PortInfo:
    name: str
    direction: str  # 'input' | 'output' | 'inout'


@dataclass
class InstanceInfo:
    """A single sub-module instantiation."""
    module_type: str
    instance_name: str
    # Maps sub-module port name → signal name in the parent module.
    connections: Dict[str, str] = field(default_factory=dict)


@dataclass
class SequentialAssignment:
    """Represents `lhs <= rhs_signals` inside an `always @(posedge clk)` block."""
    lhs: str
    rhs_signals: Set[str]
    clock: str = "clk"


@dataclass
class CombinationalAssignment:
    """Represents `assign lhs = rhs_signals` or `always @(*)` equivalent."""
    lhs: str
    rhs_signals: Set[str]


@dataclass
class ModuleInfo:
    name: str
    ports: List[PortInfo] = field(default_factory=list)
    wires: Set[str] = field(default_factory=set)
    regs: Set[str] = field(default_factory=set)
    instances: List[InstanceInfo] = field(default_factory=list)
    seq_assignments: List[SequentialAssignment] = field(default_factory=list)
    comb_assignments: List[CombinationalAssignment] = field(default_factory=list)

    @property
    def input_ports(self) -> Set[str]:
        return {p.name for p in self.ports if p.direction == "input"}

    @property
    def output_ports(self) -> Set[str]:
        return {p.name for p in self.ports if p.direction == "output"}

    def all_signals(self) -> Set[str]:
        signals: Set[str] = set()
        signals.update(p.name for p in self.ports)
        signals.update(self.wires)
        signals.update(self.regs)
        return signals


# ---------------------------------------------------------------------------
# AST helpers
# ---------------------------------------------------------------------------

def _collect_identifiers(node) -> Set[str]:
    """Recursively collect every Identifier name reachable from *node*."""
    result: Set[str] = set()
    if node is None:
        return result
    if isinstance(node, vast.Identifier):
        result.add(node.name)
        return result
    children_fn = getattr(node, "children", None)
    if children_fn:
        for child in children_fn():
            if child is not None:
                result |= _collect_identifiers(child)
    return result


def _lhs_signal_name(node) -> Optional[str]:
    """Return the base signal name from an LHS / Lvalue node."""
    if node is None:
        return None
    if isinstance(node, vast.Identifier):
        return node.name
    if isinstance(node, vast.Lvalue):
        return _lhs_signal_name(node.var)
    # Bit-select, part-select, or array index — get the base variable.
    if isinstance(node, (vast.Pointer, vast.Partselect)):
        return _lhs_signal_name(node.var)
    return None


def _senslist_is_sequential(senslist) -> Tuple[bool, Optional[str]]:
    """Return (is_sequential, clock_signal_name).

    A sensitivity list is sequential when it contains at least one
    posedge / negedge qualifier.
    """
    if senslist is None:
        return False, None

    sens_items = getattr(senslist, "list", None) or []
    for sens in sens_items:
        if not isinstance(sens, vast.Sens):
            continue
        stype = getattr(sens, "type", "")
        if stype in ("posedge", "negedge"):
            sig = getattr(sens, "sig", None)
            ids = _collect_identifiers(sig)
            return True, next(iter(ids), "clk")
    return False, None


def _extract_assignments(
    stmt,
    is_seq: bool,
    clock: str,
    seq_out: List[SequentialAssignment],
    comb_out: List[CombinationalAssignment],
) -> None:
    """Walk a statement node and collect all assignments."""
    if stmt is None:
        return

    # Leaf: a single assignment
    if isinstance(stmt, (vast.NonblockingSubstitution, vast.BlockingSubstitution)):
        lhs = _lhs_signal_name(stmt.left)
        rhs = _collect_identifiers(stmt.right)
        if lhs:
            rhs.discard(lhs)  # drop self-references
            if is_seq:
                seq_out.append(SequentialAssignment(lhs=lhs, rhs_signals=rhs, clock=clock))
            else:
                comb_out.append(CombinationalAssignment(lhs=lhs, rhs_signals=rhs))
        return

    # Block: begin … end
    if isinstance(stmt, vast.Block):
        for item in (getattr(stmt, "statements", None) or
                     getattr(stmt, "items", None) or []):
            _extract_assignments(item, is_seq, clock, seq_out, comb_out)
        return

    # If / else
    if isinstance(stmt, vast.IfStatement):
        _extract_assignments(
            getattr(stmt, "true_statement", None), is_seq, clock, seq_out, comb_out
        )
        _extract_assignments(
            getattr(stmt, "false_statement", None), is_seq, clock, seq_out, comb_out
        )
        return

    # Case
    if isinstance(stmt, vast.CaseStatement):
        for case in (getattr(stmt, "caselist", None) or []):
            _extract_assignments(
                getattr(case, "statement", None), is_seq, clock, seq_out, comb_out
            )
        return

    # Generic fallback: recurse into children that look like statements
    children_fn = getattr(stmt, "children", None)
    if children_fn:
        for child in children_fn():
            if isinstance(
                child,
                (
                    vast.NonblockingSubstitution,
                    vast.BlockingSubstitution,
                    vast.Block,
                    vast.IfStatement,
                    vast.CaseStatement,
                ),
            ):
                _extract_assignments(child, is_seq, clock, seq_out, comb_out)


# ---------------------------------------------------------------------------
# Item-level dispatcher
# ---------------------------------------------------------------------------

def _process_item(item, info: ModuleInfo, port_dir_map: Dict[str, str]) -> None:
    """Dispatch a single ModuleDef item into the ModuleInfo buckets."""

    # --- Port direction declarations ---
    if isinstance(item, vast.Input):
        name = getattr(item, "name", None)
        if name:
            port_dir_map[name] = "input"

    elif isinstance(item, vast.Output):
        name = getattr(item, "name", None)
        if name:
            port_dir_map[name] = "output"
            # `output reg` combines direction + storage
            if getattr(item, "reg", False):
                info.regs.add(name)

    elif isinstance(item, vast.Inout):
        name = getattr(item, "name", None)
        if name:
            port_dir_map[name] = "inout"

    # --- Signal declarations ---
    elif isinstance(item, vast.Wire):
        name = getattr(item, "name", None)
        if name:
            info.wires.add(name)

    elif isinstance(item, vast.Reg):
        name = getattr(item, "name", None)
        if name:
            info.regs.add(name)

    # --- Decl wrapper (pyverilog wraps some declarations in Decl) ---
    elif isinstance(item, vast.Decl):
        for sub in (getattr(item, "list", None) or []):
            _process_item(sub, info, port_dir_map)

    # --- Module instantiations ---
    elif isinstance(item, vast.InstanceList):
        module_type = getattr(item, "module", None)
        for inst in (getattr(item, "instances", None) or []):
            inst_name = getattr(inst, "name", None)
            connections: Dict[str, str] = {}
            for port_arg in (getattr(inst, "portlist", None) or []):
                if not isinstance(port_arg, vast.PortArg):
                    continue
                port_name = getattr(port_arg, "portname", None)
                argname = getattr(port_arg, "argname", None)
                if port_name and argname is not None:
                    ids = _collect_identifiers(argname)
                    if ids:
                        connections[port_name] = next(iter(ids))
            if module_type and inst_name:
                info.instances.append(
                    InstanceInfo(
                        module_type=module_type,
                        instance_name=inst_name,
                        connections=connections,
                    )
                )

    # --- Always blocks ---
    elif isinstance(item, vast.Always):
        is_seq, clock = _senslist_is_sequential(getattr(item, "sens_list", None))
        _extract_assignments(
            getattr(item, "statement", None),
            is_seq,
            clock or "clk",
            info.seq_assignments,
            info.comb_assignments,
        )

    # --- Continuous assignments ---
    elif isinstance(item, vast.Assign):
        lhs = _lhs_signal_name(getattr(item, "left", None))
        rhs = _collect_identifiers(getattr(item, "right", None))
        if lhs:
            rhs.discard(lhs)
            info.comb_assignments.append(CombinationalAssignment(lhs=lhs, rhs_signals=rhs))


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def parse_verilog(
    filename: str,
    target_modules: Optional[List[str]] = None,
) -> Dict[str, ModuleInfo]:
    """Parse *filename* and return a ``{module_name: ModuleInfo}`` mapping.

    Args:
        filename:       Path to the Verilog (.v / .sv) file.
        target_modules: When provided, only parse the named modules.
                        All modules are parsed if ``None``.

    Returns:
        Dictionary mapping each module name to its ``ModuleInfo``.
    """
    ast = _parse_file_direct(filename)
    result: Dict[str, ModuleInfo] = {}

    description = getattr(ast, "description", None)
    if description is None:
        return result

    for defn in (getattr(description, "definitions", None) or []):
        if not isinstance(defn, vast.ModuleDef):
            continue

        mod_name: str = getattr(defn, "name", "") or ""
        if not mod_name:
            continue
        if target_modules and mod_name not in target_modules:
            continue

        info = ModuleInfo(name=mod_name)
        port_dir_map: Dict[str, str] = {}

        # Ordered port names from the portlist header.
        # pyverilog produces either Port or Ioport nodes depending on
        # whether a preprocessor was used.  Handle both.
        port_names: List[str] = []
        portlist = getattr(defn, "portlist", None)
        if portlist:
            for port in (getattr(portlist, "ports", None) or []):
                # Ioport (direct-text parser): has .first = Input/Output/…
                if hasattr(port, "first") and port.first is not None:
                    first = port.first
                    pname = getattr(first, "name", None)
                    if pname:
                        # Record direction immediately from the Ioport
                        if isinstance(first, vast.Input):
                            port_dir_map[pname] = "input"
                        elif isinstance(first, vast.Output):
                            port_dir_map[pname] = "output"
                            # output reg shorthand
                            second = getattr(port, "second", None)
                            if isinstance(second, vast.Reg):
                                info.regs.add(pname)
                        elif isinstance(first, vast.Inout):
                            port_dir_map[pname] = "inout"
                        port_names.append(pname)
                else:
                    # Plain Port node (preprocessor path): just has .name
                    pname = getattr(port, "name", None)
                    if pname:
                        port_names.append(pname)

        # Walk all body items (handles declarations in the module body)
        for item in (getattr(defn, "items", None) or []):
            _process_item(item, info, port_dir_map)

        # Build ordered port list with resolved directions
        seen: Set[str] = set()
        for pname in port_names:
            direction = port_dir_map.get(pname, "unknown")
            info.ports.append(PortInfo(name=pname, direction=direction))
            seen.add(pname)
        # Any direction-declared signals not in the portlist header
        for pname, direction in port_dir_map.items():
            if pname not in seen:
                info.ports.append(PortInfo(name=pname, direction=direction))

        result[mod_name] = info

    return result
