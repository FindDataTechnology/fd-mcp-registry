#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Substrate kernel portability probe (openspec: facet-substrate-kernel task 3.5).

The single judge that the kernel "really exists": on a machine WITHOUT 壹座,
install an official pack into a third-party harness, run a turn through the
economic route, then read the same memory from a different harness. The exit
code IS the verdict; this script does not parse logs to decide.

Four states (design: docs/substrate-kernel/portability-probe-design.md):

    0  full chain      S1..S6 all pass
    1  no kernel       S1 fails: kernel cannot be loaded
    2  no host         S1 passes, S2/S3 fail: no third-party host adapter
    3  host, no mem    S1-S3 pass, S4/S5 fail: single turn works, memory ports not

Exit codes 1/2/3 are honest intermediate states, not noise. A probe that cannot
reach a segment MUST report the state it reached; it must never fabricate 0.

    python3 scripts/substrate_portability_probe.py --self-test
    python3 scripts/substrate_portability_probe.py --facet-cli <path> --pack <ref> --host claude-code
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import dataclass

# Exit codes are the verdict. Keep them stable; the chain-probes gate and any
# operator runbook depend on the numbers, not on message text.
EXIT_PASS = 0
EXIT_NO_KERNEL = 1
EXIT_NO_HOST = 2
EXIT_NO_MEMORY = 3


@dataclass
class Segment:
    name: str
    ok: bool
    detail: str


def verdict_for(segments: list[Segment]) -> int:
    """Map segment outcomes to the four-state exit code, in dependency order."""
    by_name = {s.name: s for s in segments}
    if not by_name.get("S1_kernel_load", Segment("S1_kernel_load", False, "missing")).ok:
        return EXIT_NO_KERNEL
    if not by_name.get("S2_install", Segment("S2_install", False, "missing")).ok:
        return EXIT_NO_HOST
    if not by_name.get("S3_turn", Segment("S3_turn", False, "missing")).ok:
        return EXIT_NO_HOST
    if not by_name.get("S4_economic", Segment("S4_economic", False, "missing")).ok:
        return EXIT_NO_MEMORY
    if not by_name.get("S5_memory", Segment("S5_memory", False, "missing")).ok:
        return EXIT_NO_MEMORY
    if not by_name.get("S6_offline", Segment("S6_offline", False, "missing")).ok:
        return EXIT_NO_MEMORY
    return EXIT_PASS


def _run(argv: list[str], timeout: int = 120) -> tuple[int, str]:
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
    except FileNotFoundError as exc:
        return 127, f"not found: {exc}"
    except subprocess.TimeoutExpired:
        return 124, "timed out"
    return proc.returncode, (proc.stdout + proc.stderr).strip()


def probe_real(facet_cli: str, pack: str, host: str) -> list[Segment]:
    """Run the real chain. Honest about the first segment it cannot reach."""
    segments: list[Segment] = []

    # S1: kernel loads. The facet CLI is the portable entry point today; if it is
    # absent or unloadable, the chain stops at "no kernel".
    code, out = _run(["node", facet_cli, "--version"])
    segments.append(Segment("S1_kernel_load", code == 0, f"exit={code} {out[:200]}"))
    if not segments[-1].ok:
        return segments

    # S2: install the pack into the third-party host. Without the CLI's install
    # subcommand this is the "no host adapter" state.
    code, out = _run(["node", facet_cli, "install", pack, "--target", host])
    segments.append(Segment("S2_install", code == 0, f"exit={code} {out[:200]}"))
    if not segments[-1].ok:
        return segments

    # S3-S6 are host- and environment-specific; the real implementation wires them
    # in P2/P3. Until then, report them unreached rather than fabricate success,
    # so the exit code honestly lands at 2 or 3 and the operator sees the gap.
    segments.append(Segment("S3_turn", False, "unreached: turn driver not wired"))
    segments.append(Segment("S4_economic", False, "unreached"))
    segments.append(Segment("S5_memory", False, "unreached"))
    segments.append(Segment("S6_offline", False, "unreached"))
    return segments


def self_test() -> int:
    """Assert the four-state mapping and the negative examples fire on real inputs."""
    ok = True

    def check(label: str, expected: int, segments: list[Segment]) -> None:
        nonlocal ok
        got = verdict_for(segments)
        passed = got == expected
        ok = ok and passed
        print(f"[{'ok' if passed else 'FAIL'}] {label}: expected={expected} got={got}")

    full = [Segment("S1_kernel_load", True, ""), Segment("S2_install", True, ""),
            Segment("S3_turn", True, ""), Segment("S4_economic", True, ""),
            Segment("S5_memory", True, ""), Segment("S6_offline", True, "")]
    check("full chain -> 0", EXIT_PASS, full)
    check("no kernel -> 1", EXIT_NO_KERNEL, [Segment("S1_kernel_load", False, "")])
    check("kernel, no host -> 2", EXIT_NO_HOST,
          [Segment("S1_kernel_load", True, ""), Segment("S2_install", False, "")])
    check("turn ok, memory fails -> 3", EXIT_NO_MEMORY,
          [Segment("S1_kernel_load", True, ""), Segment("S2_install", True, ""),
           Segment("S3_turn", True, ""), Segment("S4_economic", True, ""),
           Segment("S5_memory", False, "")])

    # Negative: document-only evidence must NOT read as pass.
    check("negative: no segments -> 1 (not 0)", EXIT_NO_KERNEL, [])
    print(json.dumps({"self_test_ok": ok}, ensure_ascii=False))
    return 0 if ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Substrate kernel portability probe (four-state exit code).",
        epilog="python3 scripts/substrate_portability_probe.py --self-test",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--self-test", action="store_true", help="run the verdict-mapping self test")
    parser.add_argument("--facet-cli", default="", help="path to the facet CLI entry")
    parser.add_argument("--pack", default="", help="pack reference to install")
    parser.add_argument("--host", default="claude-code", help="third-party harness target")
    args = parser.parse_args()

    if args.self_test:
        return self_test()

    if not args.facet_cli or not args.pack:
        print("real run needs --facet-cli and --pack (use --self-test for the mapping check)",
              file=sys.stderr)
        return EXIT_NO_KERNEL

    segments = probe_real(args.facet_cli, args.pack, args.host)
    verdict = verdict_for(segments)
    print(json.dumps({"verdict": verdict, "segments": [s.__dict__ for s in segments]},
                     ensure_ascii=False, indent=2))
    return verdict


if __name__ == "__main__":
    sys.exit(main())
