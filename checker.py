#!/usr/bin/env python3
"""Static Verilog Latency Checker — CLI entry point.

Usage:
    python checker.py --config latency_rules.yaml [--verbose] [--debug-graph]

Exit codes:
    0  All rules passed.
    1  One or more rules failed or errored.
    2  Configuration / file error.
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import List

from latency_checker.config_loader import Config, ModuleConfig, load_config
from latency_checker.reporter import RuleResult, RuleStatus, print_graph_debug, print_results
from latency_checker.signal_graph import (
    build_latency_graph,
    compute_all_latencies,
    compute_max_latency,
    compute_min_latency,
    find_path_details,
)
from latency_checker.verilog_parser import parse_verilog


# ---------------------------------------------------------------------------
# Rule evaluation
# ---------------------------------------------------------------------------

def _evaluate_rule(
    module_name: str,
    from_signal: str,
    to_signal: str,
    expected_cycles: int,
    check: str,
    description: str,
    graph,
) -> RuleResult:
    """Evaluate a single latency rule against the signal graph."""

    if not graph.has_node(from_signal):
        return RuleResult(
            module_name=module_name,
            from_signal=from_signal,
            to_signal=to_signal,
            expected_cycles=expected_cycles,
            check=check,
            actual_latency=None,
            status=RuleStatus.ERROR,
            description=description,
            error_message=(
                f"Source signal '{from_signal}' not found in module '{module_name}'."
            ),
        )

    if not graph.has_node(to_signal):
        return RuleResult(
            module_name=module_name,
            from_signal=from_signal,
            to_signal=to_signal,
            expected_cycles=expected_cycles,
            check=check,
            actual_latency=None,
            status=RuleStatus.ERROR,
            description=description,
            error_message=(
                f"Destination signal '{to_signal}' not found in module '{module_name}'."
            ),
        )

    # Choose the latency metric according to the check type.
    if check == "exact":
        # For "exact" we verify all paths have the same latency equal to expected.
        all_latencies = compute_all_latencies(graph, from_signal, to_signal)
        if not all_latencies:
            return RuleResult(
                module_name=module_name,
                from_signal=from_signal,
                to_signal=to_signal,
                expected_cycles=expected_cycles,
                check=check,
                actual_latency=None,
                status=RuleStatus.ERROR,
                description=description,
                error_message=(
                    f"No path found from '{from_signal}' to '{to_signal}'."
                ),
            )
        min_lat = min(all_latencies)
        max_lat = max(all_latencies)
        # All paths must equal expected_cycles
        passed = (min_lat == max_lat == expected_cycles)
        actual = min_lat if min_lat == max_lat else None
        err = ""
        if not passed:
            if min_lat != max_lat:
                err = (
                    f"Multiple path latencies found: {all_latencies}. "
                    f"Expected exactly {expected_cycles}."
                )
            else:
                err = ""
        return RuleResult(
            module_name=module_name,
            from_signal=from_signal,
            to_signal=to_signal,
            expected_cycles=expected_cycles,
            check=check,
            actual_latency=min_lat,
            status=RuleStatus.PASS if passed else RuleStatus.FAIL,
            description=description,
            error_message=err,
        )

    elif check == "min":
        actual = compute_min_latency(graph, from_signal, to_signal)
        if actual is None:
            return RuleResult(
                module_name=module_name,
                from_signal=from_signal,
                to_signal=to_signal,
                expected_cycles=expected_cycles,
                check=check,
                actual_latency=None,
                status=RuleStatus.ERROR,
                description=description,
                error_message=(
                    f"No path found from '{from_signal}' to '{to_signal}'."
                ),
            )
        passed = actual >= expected_cycles
        return RuleResult(
            module_name=module_name,
            from_signal=from_signal,
            to_signal=to_signal,
            expected_cycles=expected_cycles,
            check=check,
            actual_latency=actual,
            status=RuleStatus.PASS if passed else RuleStatus.FAIL,
            description=description,
        )

    elif check == "max":
        actual = compute_max_latency(graph, from_signal, to_signal)
        if actual is None:
            return RuleResult(
                module_name=module_name,
                from_signal=from_signal,
                to_signal=to_signal,
                expected_cycles=expected_cycles,
                check=check,
                actual_latency=None,
                status=RuleStatus.ERROR,
                description=description,
                error_message=(
                    f"No path found from '{from_signal}' to '{to_signal}'."
                ),
            )
        passed = actual <= expected_cycles
        return RuleResult(
            module_name=module_name,
            from_signal=from_signal,
            to_signal=to_signal,
            expected_cycles=expected_cycles,
            check=check,
            actual_latency=actual,
            status=RuleStatus.PASS if passed else RuleStatus.FAIL,
            description=description,
        )

    else:
        return RuleResult(
            module_name=module_name,
            from_signal=from_signal,
            to_signal=to_signal,
            expected_cycles=expected_cycles,
            check=check,
            actual_latency=None,
            status=RuleStatus.ERROR,
            description=description,
            error_message=f"Unknown check type '{check}'.",
        )


# ---------------------------------------------------------------------------
# Module processing
# ---------------------------------------------------------------------------

def _check_module(
    mod_cfg: ModuleConfig, verbose: bool, debug_graph: bool
) -> List[RuleResult]:
    """Parse the Verilog file, build the graph, and evaluate all rules."""

    results: List[RuleResult] = []

    # ---- parse Verilog -----------------------------------------------------
    if not os.path.exists(mod_cfg.file):
        for rule in mod_cfg.rules:
            results.append(
                RuleResult(
                    module_name=mod_cfg.name,
                    from_signal=rule.from_signal,
                    to_signal=rule.to_signal,
                    expected_cycles=rule.expected_cycles,
                    check=rule.check,
                    actual_latency=None,
                    status=RuleStatus.ERROR,
                    description=rule.description,
                    error_message=f"Verilog file not found: {mod_cfg.file}",
                )
            )
        return results

    try:
        modules = parse_verilog(mod_cfg.file, target_modules=[mod_cfg.name])
    except Exception as exc:
        for rule in mod_cfg.rules:
            results.append(
                RuleResult(
                    module_name=mod_cfg.name,
                    from_signal=rule.from_signal,
                    to_signal=rule.to_signal,
                    expected_cycles=rule.expected_cycles,
                    check=rule.check,
                    actual_latency=None,
                    status=RuleStatus.ERROR,
                    description=rule.description,
                    error_message=f"Failed to parse '{mod_cfg.file}': {exc}",
                )
            )
        return results

    if mod_cfg.name not in modules:
        for rule in mod_cfg.rules:
            results.append(
                RuleResult(
                    module_name=mod_cfg.name,
                    from_signal=rule.from_signal,
                    to_signal=rule.to_signal,
                    expected_cycles=rule.expected_cycles,
                    check=rule.check,
                    actual_latency=None,
                    status=RuleStatus.ERROR,
                    description=rule.description,
                    error_message=(
                        f"Module '{mod_cfg.name}' not found in '{mod_cfg.file}'."
                    ),
                )
            )
        return results

    module_info = modules[mod_cfg.name]

    if verbose:
        print(f"\n[INFO] Module '{mod_cfg.name}' parsed from '{mod_cfg.file}'")
        print(f"       Ports      : {[p.name for p in module_info.ports]}")
        print(f"       Wires      : {sorted(module_info.wires)}")
        print(f"       Regs       : {sorted(module_info.regs)}")
        print(f"       Instances  : {[i.instance_name for i in module_info.instances]}")
        print(f"       Seq assigns: {len(module_info.seq_assignments)}")
        print(f"       Comb assigns: {len(module_info.comb_assignments)}")

    # ---- build graph -------------------------------------------------------
    graph = build_latency_graph(
        module_info, sub_module_latencies=mod_cfg.sub_module_latencies
    )

    if debug_graph:
        print_graph_debug(mod_cfg.name, graph)

    # ---- evaluate rules ----------------------------------------------------
    for rule in mod_cfg.rules:
        result = _evaluate_rule(
            module_name=mod_cfg.name,
            from_signal=rule.from_signal,
            to_signal=rule.to_signal,
            expected_cycles=rule.expected_cycles,
            check=rule.check,
            description=rule.description,
            graph=graph,
        )

        if verbose and result.status == RuleStatus.PASS:
            details = find_path_details(graph, rule.from_signal, rule.to_signal)
            if details:
                lat, path = details
                print(
                    f"  [PASS] {rule.from_signal} → {rule.to_signal}  "
                    f"({lat} cycle(s))  path: {' → '.join(path)}"
                )

        results.append(result)

    return results


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _build_argument_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="checker.py",
        description=(
            "Static Verilog Latency Checker — verifies clock-cycle latency "
            "rules defined in a YAML config without simulation."
        ),
    )
    p.add_argument(
        "--config",
        required=True,
        metavar="FILE",
        help="Path to the YAML rules configuration file.",
    )
    p.add_argument(
        "--verbose", "-v",
        action="store_true",
        help="Print extra parse / graph information.",
    )
    p.add_argument(
        "--debug-graph",
        action="store_true",
        help="Dump the full signal graph edges for every module.",
    )
    return p


def main() -> int:
    parser = _build_argument_parser()
    args = parser.parse_args()

    # ---- load config -------------------------------------------------------
    try:
        config: Config = load_config(args.config)
    except (FileNotFoundError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    # ---- check every module ------------------------------------------------
    all_results: List[RuleResult] = []
    for mod_cfg in config.modules:
        all_results.extend(
            _check_module(mod_cfg, verbose=args.verbose, debug_graph=args.debug_graph)
        )

    # ---- print results -----------------------------------------------------
    print_results(all_results, verbose=args.verbose)

    # ---- exit code ---------------------------------------------------------
    from latency_checker.reporter import RuleStatus as RS
    any_fail = any(r.status in (RS.FAIL, RS.ERROR) for r in all_results)
    return 1 if any_fail else 0


if __name__ == "__main__":
    sys.exit(main())
