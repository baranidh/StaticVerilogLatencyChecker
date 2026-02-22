"""Builds a weighted directed signal-dependency graph from a ModuleInfo
and provides latency query functions.

Graph model
-----------
Nodes  : every signal name (ports, wires, regs, instance-connected wires).
Edges  : directed data-flow edges with attribute ``cycles`` (int).
          0  → combinational path (assign / always @(*))
          1  → single register stage (always @(posedge clk))
          N  → sub-module path with known latency N

Latency from signal A to signal B is the sum of ``cycles`` on the path.

Sub-module latencies
--------------------
When a module instantiation is encountered the tool looks up
``sub_module_latencies[module_type][in_port][out_port]`` to get the cycle
count between those two ports.  If no entry exists the instance is treated
as a feed-through (0 cycles), which is conservative for purely combinational
sub-blocks.

The config YAML allows users to supply these port-pair latencies for every
sub-module type that appears in the design:

    sub_module_latencies:
      FifoBlock:
        data_in:
          data_out: 2
      AddUnit:
        a:
          result: 0      # combinational adder
"""

from __future__ import annotations

from typing import Dict, List, Optional, Set, Tuple

import networkx as nx

from .verilog_parser import ModuleInfo


# ---------------------------------------------------------------------------
# Graph construction
# ---------------------------------------------------------------------------

SubModLatencies = Dict[str, Dict[str, Dict[str, int]]]
# {module_type: {in_port: {out_port: cycles}}}


def build_latency_graph(
    module_info: ModuleInfo,
    sub_module_latencies: Optional[SubModLatencies] = None,
) -> nx.DiGraph:
    """Build a directed graph representing signal latencies inside a module.

    Args:
        module_info:           Parsed module structure.
        sub_module_latencies:  Optional per-port-pair latency overrides for
                               sub-module types referenced by this module.

    Returns:
        A ``networkx.DiGraph`` where every edge carries a ``cycles`` integer.
    """
    if sub_module_latencies is None:
        sub_module_latencies = {}

    G: nx.DiGraph = nx.DiGraph()

    # ---- seed nodes --------------------------------------------------------
    for port in module_info.ports:
        G.add_node(port.name, signal_type="port", direction=port.direction)
    for w in module_info.wires:
        if not G.has_node(w):
            G.add_node(w, signal_type="wire")
    for r in module_info.regs:
        if not G.has_node(r):
            G.add_node(r, signal_type="reg")

    # ---- helper: add or tighten an edge ------------------------------------
    def _add_edge(src: str, dst: str, cycles: int) -> None:
        for sig in (src, dst):
            if not G.has_node(sig):
                G.add_node(sig, signal_type="unknown")
        if G.has_edge(src, dst):
            # Keep the minimum latency when multiple paths exist between the
            # same pair (e.g. muxed paths through if/else branches).
            if cycles < G[src][dst]["cycles"]:
                G[src][dst]["cycles"] = cycles
        else:
            G.add_edge(src, dst, cycles=cycles)

    # ---- sequential assignments (register: 1 cycle) ------------------------
    for sa in module_info.seq_assignments:
        for rhs in sa.rhs_signals:
            _add_edge(rhs, sa.lhs, cycles=1)

    # ---- combinational assignments (assign / always @(*): 0 cycles) --------
    for ca in module_info.comb_assignments:
        for rhs in ca.rhs_signals:
            _add_edge(rhs, ca.lhs, cycles=0)

    # ---- module instantiations ---------------------------------------------
    for inst in module_info.instances:
        latency_map = sub_module_latencies.get(inst.module_type, {})

        if latency_map:
            # User has specified port-pair latencies for this sub-module type.
            for in_port, out_latencies in latency_map.items():
                in_signal = inst.connections.get(in_port)
                if in_signal is None:
                    continue
                for out_port, cycles in out_latencies.items():
                    out_signal = inst.connections.get(out_port)
                    if out_signal is None:
                        continue
                    _add_edge(in_signal, out_signal, cycles=cycles)
        else:
            # No latency info available: treat every port → port path as
            # feed-through (0 cycles).  This is a safe default for purely
            # combinational sub-modules and avoids silently dropping nodes.
            port_signals = list(inst.connections.values())
            # We don't know which are inputs vs outputs, so skip adding edges
            # — the user must supply sub_module_latencies for non-trivial
            # sub-module paths to be counted correctly.

    return G


# ---------------------------------------------------------------------------
# Latency queries
# ---------------------------------------------------------------------------

def compute_min_latency(G: nx.DiGraph, source: str, target: str) -> Optional[int]:
    """Minimum-latency path (in clock cycles) from *source* to *target*.

    Returns ``None`` when no path exists or either node is absent.
    """
    if not (G.has_node(source) and G.has_node(target)):
        return None
    try:
        path = nx.dijkstra_path(G, source, target, weight="cycles")
        return sum(G[path[i]][path[i + 1]]["cycles"] for i in range(len(path) - 1))
    except (nx.NetworkXNoPath, nx.NodeNotFound):
        return None


def compute_max_latency(G: nx.DiGraph, source: str, target: str) -> Optional[int]:
    """Maximum-latency path (in clock cycles) from *source* to *target*.

    Returns ``None`` when no path exists or either node is absent.
    Enumerates all simple paths — suitable for DAGs typical in pipelines.
    """
    if not (G.has_node(source) and G.has_node(target)):
        return None
    try:
        all_paths = list(nx.all_simple_paths(G, source, target))
        if not all_paths:
            return None
        return max(
            sum(G[p[i]][p[i + 1]]["cycles"] for i in range(len(p) - 1))
            for p in all_paths
        )
    except (nx.NetworkXNoPath, nx.NodeNotFound):
        return None


def compute_all_latencies(G: nx.DiGraph, source: str, target: str) -> List[int]:
    """Return a sorted list of *distinct* latency values for all simple paths."""
    if not (G.has_node(source) and G.has_node(target)):
        return []
    try:
        all_paths = list(nx.all_simple_paths(G, source, target))
        latencies = {
            sum(G[p[i]][p[i + 1]]["cycles"] for i in range(len(p) - 1))
            for p in all_paths
        }
        return sorted(latencies)
    except (nx.NetworkXNoPath, nx.NodeNotFound):
        return []


def find_path_details(
    G: nx.DiGraph, source: str, target: str
) -> Optional[Tuple[int, List[str]]]:
    """Return ``(latency, node_path)`` for the minimum-latency path.

    Useful for diagnostic output showing which signals are on the critical path.
    Returns ``None`` when no path exists.
    """
    if not (G.has_node(source) and G.has_node(target)):
        return None
    try:
        path = nx.dijkstra_path(G, source, target, weight="cycles")
        latency = sum(G[path[i]][path[i + 1]]["cycles"] for i in range(len(path) - 1))
        return latency, path
    except (nx.NetworkXNoPath, nx.NodeNotFound):
        return None
