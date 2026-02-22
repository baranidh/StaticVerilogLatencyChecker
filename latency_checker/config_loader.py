"""Loads and validates the YAML latency-rule configuration.

Config schema
-------------

    # latency_rules.yaml
    settings:
      clock_signal: clk       # default clock signal name
      verilog_root: rtl/      # optional: prepended to relative file paths

    modules:
      - name: MyPipeline          # Verilog module name (must match module declaration)
        file: rtl/my_pipeline.v   # path to the .v file (relative to config or verilog_root)
        clock_signal: clk         # optional override for this module
        sub_module_latencies:     # optional: port-pair latency for sub-modules
          SubModuleType:
            input_port:
              output_port: <cycles>
        rules:
          - from: data_in         # source signal name
            to: data_out          # destination signal — can be a list
            expected_cycles: 3    # expected clock-cycle latency
            check: exact          # 'exact' | 'min' | 'max'
            description: "3-stage pipeline"   # optional human-readable label

Checks
------
* ``exact``  — latency must equal ``expected_cycles``  (default)
* ``min``    — latency must be >= ``expected_cycles``
* ``max``    — latency must be <= ``expected_cycles``
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Dict, List, Optional

import yaml


VALID_CHECKS = ("exact", "min", "max")


@dataclass
class LatencyRule:
    from_signal: str
    to_signal: str
    expected_cycles: int
    check: str = "exact"
    description: str = ""

    def __post_init__(self) -> None:
        if self.check not in VALID_CHECKS:
            raise ValueError(
                f"Invalid check type '{self.check}'. Must be one of {VALID_CHECKS}."
            )
        if self.expected_cycles < 0:
            raise ValueError(
                f"expected_cycles must be >= 0, got {self.expected_cycles}."
            )


@dataclass
class ModuleConfig:
    name: str
    file: str                              # resolved absolute path
    clock_signal: str = "clk"
    # {module_type: {in_port: {out_port: cycles}}}
    sub_module_latencies: Dict[str, Dict[str, Dict[str, int]]] = field(
        default_factory=dict
    )
    rules: List[LatencyRule] = field(default_factory=list)


@dataclass
class Config:
    modules: List[ModuleConfig]
    settings: dict = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Parsing helpers
# ---------------------------------------------------------------------------

def _resolve_path(raw_path: str, config_dir: str, verilog_root: str) -> str:
    """Resolve a potentially relative file path.

    Priority:
      1. Absolute paths are kept as-is.
      2. verilog_root (relative to config dir) is prepended when set.
      3. Falls back to config dir.
    """
    if os.path.isabs(raw_path):
        return raw_path
    if verilog_root:
        candidate = os.path.join(config_dir, verilog_root, raw_path)
        if os.path.exists(candidate):
            return os.path.abspath(candidate)
    return os.path.abspath(os.path.join(config_dir, raw_path))


def _parse_rules(rules_data: List[dict]) -> List[LatencyRule]:
    """Expand rule entries into LatencyRule objects.

    The ``to`` field can be either a single signal name (str) or a list of
    signal names.  Each target becomes its own LatencyRule.
    """
    rules: List[LatencyRule] = []
    for entry in (rules_data or []):
        from_signal = entry.get("from")
        if not from_signal:
            raise ValueError("Each rule must have a 'from' field.")

        expected_cycles = entry.get("expected_cycles")
        if expected_cycles is None:
            raise ValueError(
                f"Rule for '{from_signal}' is missing 'expected_cycles'."
            )

        check = entry.get("check", "exact")
        description = entry.get("description", "")

        to_value = entry.get("to")
        if to_value is None:
            raise ValueError(f"Rule for '{from_signal}' is missing 'to'.")

        targets = to_value if isinstance(to_value, list) else [to_value]
        for target in targets:
            rules.append(
                LatencyRule(
                    from_signal=from_signal,
                    to_signal=target,
                    expected_cycles=int(expected_cycles),
                    check=check,
                    description=description,
                )
            )
    return rules


def _parse_sub_module_latencies(raw: dict) -> Dict[str, Dict[str, Dict[str, int]]]:
    """Validate and return the sub_module_latencies structure."""
    result: Dict[str, Dict[str, Dict[str, int]]] = {}
    for mod_type, port_map in (raw or {}).items():
        result[mod_type] = {}
        for in_port, out_map in (port_map or {}).items():
            result[mod_type][in_port] = {}
            for out_port, cycles in (out_map or {}).items():
                result[mod_type][in_port][out_port] = int(cycles)
    return result


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def load_config(config_path: str) -> Config:
    """Load and validate the YAML configuration file.

    Args:
        config_path: Path to the ``.yaml`` / ``.yml`` rule file.

    Returns:
        A populated ``Config`` object.

    Raises:
        FileNotFoundError: When the config file does not exist.
        ValueError:        When the config is structurally invalid.
    """
    config_path = os.path.abspath(config_path)
    if not os.path.exists(config_path):
        raise FileNotFoundError(f"Config file not found: {config_path}")

    with open(config_path, "r") as fh:
        data = yaml.safe_load(fh)

    if not isinstance(data, dict):
        raise ValueError("Config file must be a YAML mapping at the top level.")

    settings: dict = data.get("settings", {}) or {}
    config_dir = os.path.dirname(config_path)
    verilog_root = settings.get("verilog_root", "")
    global_clock = settings.get("clock_signal", "clk")

    raw_modules = data.get("modules")
    if not raw_modules:
        raise ValueError("Config must contain at least one entry under 'modules'.")

    modules: List[ModuleConfig] = []
    for idx, mod_data in enumerate(raw_modules):
        name = mod_data.get("name")
        if not name:
            raise ValueError(f"Module entry #{idx} is missing 'name'.")

        raw_file = mod_data.get("file")
        if not raw_file:
            raise ValueError(f"Module '{name}' is missing 'file'.")

        resolved_file = _resolve_path(raw_file, config_dir, verilog_root)

        clock = mod_data.get("clock_signal", global_clock)

        sub_lat = _parse_sub_module_latencies(
            mod_data.get("sub_module_latencies", {})
        )

        rules = _parse_rules(mod_data.get("rules", []))

        modules.append(
            ModuleConfig(
                name=name,
                file=resolved_file,
                clock_signal=clock,
                sub_module_latencies=sub_lat,
                rules=rules,
            )
        )

    return Config(modules=modules, settings=settings)
