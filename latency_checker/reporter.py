"""Formats and prints rule check results to stdout / stderr."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, auto
from typing import List, Optional


class RuleStatus(Enum):
    PASS = auto()
    FAIL = auto()
    ERROR = auto()   # e.g. signal not found, no path


@dataclass
class RuleResult:
    module_name: str
    from_signal: str
    to_signal: str
    expected_cycles: int
    check: str
    actual_latency: Optional[int]   # None when path could not be found
    status: RuleStatus
    description: str = ""
    error_message: str = ""         # populated for ERROR status


def _status_label(status: RuleStatus) -> str:
    return {
        RuleStatus.PASS:  "PASS",
        RuleStatus.FAIL:  "FAIL",
        RuleStatus.ERROR: "ERROR",
    }[status]


def _check_description(result: RuleResult) -> str:
    check_map = {
        "exact": f"== {result.expected_cycles}",
        "min":   f">= {result.expected_cycles}",
        "max":   f"<= {result.expected_cycles}",
    }
    return check_map.get(result.check, f"? {result.expected_cycles}")


def print_results(results: List[RuleResult], verbose: bool = False) -> None:
    """Print a human-readable summary of all rule results."""

    if not results:
        print("No rules to check.")
        return

    # Group by module
    by_module: dict = {}
    for r in results:
        by_module.setdefault(r.module_name, []).append(r)

    total = len(results)
    passed = sum(1 for r in results if r.status == RuleStatus.PASS)
    failed = sum(1 for r in results if r.status == RuleStatus.FAIL)
    errors = sum(1 for r in results if r.status == RuleStatus.ERROR)

    print()
    print("=" * 72)
    print("  Static Verilog Latency Checker — Results")
    print("=" * 72)

    for mod_name, mod_results in by_module.items():
        print(f"\nModule: {mod_name}")
        print("-" * 60)
        for r in mod_results:
            label = _status_label(r.status)
            check_str = _check_description(r)
            actual_str = (
                str(r.actual_latency) if r.actual_latency is not None else "N/A"
            )
            desc_part = f"  [{r.description}]" if r.description else ""

            print(
                f"  [{label:5s}]  {r.from_signal} → {r.to_signal}"
                f"  |  expected {check_str} cycles  |  actual {actual_str}{desc_part}"
            )
            if r.status == RuleStatus.ERROR and r.error_message:
                print(f"           ERROR: {r.error_message}")
            elif r.status == RuleStatus.FAIL:
                print(
                    f"           FAIL:  actual latency {actual_str} does not satisfy"
                    f" {check_str}"
                )

    print()
    print("=" * 72)
    print(f"  Total: {total}  |  Passed: {passed}  |  Failed: {failed}  |  Errors: {errors}")
    print("=" * 72)
    print()


def print_graph_debug(module_name: str, graph) -> None:
    """Print all graph edges for debugging."""
    print(f"\n[DEBUG] Signal graph for module '{module_name}':")
    print(f"  Nodes ({graph.number_of_nodes()}): {sorted(graph.nodes())}")
    print(f"  Edges ({graph.number_of_edges()}):")
    for src, dst, data in sorted(graph.edges(data=True)):
        print(f"    {src} → {dst}  ({data.get('cycles', '?')} cycle(s))")
    print()
