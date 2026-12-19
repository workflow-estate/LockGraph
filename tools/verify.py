#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Refine LLVM lock-cycle witnesses using an SMT simultaneous-hold model."""
import argparse
import collections
import json
import pathlib
import re
import subprocess
import sys

MAX_EVIDENCE = 10000
MAX_MEMBERSHIPS = 100000
MODEL_NAME = "exclusive-mutex-cycle-v1"


def validate(candidate):
    cycle = candidate["cycle"]
    alternatives = candidate["alternatives"]
    if (not isinstance(cycle, list) or len(cycle) < 2
            or any(not isinstance(lock, str) or not lock for lock in cycle)
            or cycle[0] != cycle[-1] or len(set(cycle[:-1])) != len(cycle) - 1
            or not isinstance(alternatives, list)
            or len(alternatives) != len(cycle) - 1):
        raise ValueError("invalid simple directed cycle")
    for source, row in zip(cycle, alternatives):
        if not isinstance(row, list) or not row:
            raise ValueError("cycle edge without evidence")
        for e in row:
            if (not isinstance(e["held"], list)
                    or any(not isinstance(lock, str) or not lock for lock in e["held"])
                    or source not in e["held"]
                    or any(not isinstance(e[k], str) for k in ("root", "function", "location"))):
                raise ValueError("invalid lock evidence")
    return alternatives


def encode(candidate, timeout_ms):
    """Choose one evidence per cycle edge; no mutex may have two owners."""
    rows = validate(candidate)
    if sum(map(len, rows)) > MAX_EVIDENCE:
        raise OverflowError("evidence budget exceeded")
    holders = collections.defaultdict(lambda: collections.defaultdict(list))
    lines = ["(set-logic QF_LIA)", "(set-option :produce-models true)",
             f"(set-option :timeout {timeout_ms})"]
    memberships = 0
    for i, row in enumerate(rows):
        lines.append(f"(declare-const w{i} Int)")
        lines.append(f"(assert (and (<= 0 w{i}) (< w{i} {len(row)})))")
        for j, evidence in enumerate(row):
            for lock in set(evidence["held"]):
                holders[lock][i].append(j)
                memberships += 1
                if memberships > MAX_MEMBERSHIPS:
                    raise OverflowError("lock membership budget exceeded")
    # For each mutex, sum the number of chosen participants holding it.
    # The edge target is owned by the next participant because that edge's
    # source is required in every one of its evidence alternatives.
    for lock in sorted(holders):
        participants = holders[lock]
        if len(participants) < 2:
            continue
        terms = []
        for i, indices in sorted(participants.items()):
            predicates = [f"(= w{i} {j})" for j in indices]
            condition = predicates[0] if len(predicates) == 1 else "(or " + " ".join(predicates) + ")"
            terms.append(f"(ite {condition} 1 0)")
        lines.append("(assert (<= (+ " + " ".join(terms) + ") 1))")
    return "\n".join(lines) + "\n(check-sat)\n"


def invoke(z3, formula, timeout_ms):
    result = subprocess.run([z3, "-in", "-smt2"], input=formula,
                            capture_output=True, text=True,
                            timeout=timeout_ms / 1000 + 2)
    if result.returncode:
        raise RuntimeError(f"solver exit {result.returncode}: {result.stderr or result.stdout}")
    return result.stdout.strip()


def verify(candidate, z3, timeout_ms, smt_file=None):
    result = {"cycle": candidate["cycle"], "status": "UNKNOWN"}
    try:
        formula = encode(candidate, timeout_ms)
        if smt_file is not None:
            smt_file.write_text(formula)
            result["smt2"] = str(smt_file)
        answer = invoke(z3, formula, timeout_ms)
        if answer == "unsat":
            return dict(result, status="UNSAT",
                        reason="No simultaneous exclusive ownership assignment among recorded evidence")
        if answer != "sat":
            return dict(result, reason=f"solver returned {answer}")
        rows = candidate["alternatives"]
        model_query = formula + "(get-value (" + " ".join(f"w{i}" for i in range(len(rows))) + "))\n"
        model = invoke(z3, model_query, timeout_ms)
        if not model.startswith("sat\n"):
            raise RuntimeError(f"model unavailable: {model}")
        pairs = re.findall(r"\(w(\d+)\s+(\d+)\)", model)
        selected = {int(i): int(j) for i, j in pairs}
        if (len(pairs) != len(rows) or set(selected) != set(range(len(rows)))
                or any(not 0 <= selected[i] < len(row) for i, row in enumerate(rows))):
            raise RuntimeError("invalid solver witness")
        witness = []
        owned = set()
        for i, row in enumerate(rows):
            e = row[selected[i]]
            if owned.intersection(e["held"]):
                raise RuntimeError("solver witness violates mutex exclusivity")
            owned.update(e["held"])
            witness.append(dict(e, waits_for=candidate["cycle"][i+1],
                                evidence_index=selected[i], participant=i))
        return dict(result, status="SAT", witness=witness,
                    reason="Simultaneous ownership is feasible in the abstraction; runtime reachability not established")
    except (OSError, subprocess.TimeoutExpired, RuntimeError, OverflowError) as exc:
        return dict(result, reason=str(exc))


def run(model, z3, timeout_ms, smt_dir=None):
    if model["schema_version"] != 1 or not isinstance(model["candidates"], list):
        raise ValueError("unsupported LockGraph model schema")
    if not isinstance(model["limitations"], list) or any(
            not isinstance(x, str) for x in model["limitations"]):
        raise ValueError("invalid analysis limitations")
    # Validate before running any solver.
    for c in model["candidates"]:
        validate(c)
    if smt_dir is not None:
        smt_dir.mkdir(parents=True, exist_ok=True)
    try:
        version = subprocess.run([z3, "-version"], capture_output=True, text=True,
                                 check=True, timeout=3).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        version = "unavailable"
    results = [verify(c, z3, timeout_ms,
                      smt_dir / f"cycle-{i:04d}.smt2" if smt_dir is not None else None)
               for i, c in enumerate(model["candidates"])]
    return {
        "schema_version": 1, "model": MODEL_NAME, "solver": version,
        "timeout_ms_per_query": timeout_ms,
        "analysis_limitations": model["limitations"],
        "coverage": "DFS cycle witnesses only; recorded locksets, not program paths or schedules",
        "results": results,
        "summary": {s: sum(r["status"] == s for r in results) for s in ("SAT", "UNSAT", "UNKNOWN")},
        "deadlock_freedom_proven": False,
    }


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    inputs = p.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--model", type=pathlib.Path, help="JSON from export-lockgraph")
    inputs.add_argument("--bitcode", type=pathlib.Path, help="LLVM bitcode to analyze")
    p.add_argument("--opt", default="opt")
    p.add_argument("--plugin", type=pathlib.Path)
    p.add_argument("--z3", default="z3")
    p.add_argument("--timeout-ms", type=int, default=5000)
    p.add_argument("--analysis-timeout", type=int, default=120)
    p.add_argument("--smt-dir", type=pathlib.Path, help="Save replayable SMT-LIB queries")
    args = p.parse_args(argv)
    if args.timeout_ms <= 0 or args.analysis_timeout <= 0:
        p.error("timeouts must be positive")
    if args.bitcode and not args.plugin:
        p.error("--bitcode requires --plugin")
    try:
        if args.model:
            model = json.loads(args.model.read_text())
        else:
            analysis = subprocess.run(
                [args.opt, f"-load-pass-plugin={args.plugin.resolve()}",
                 "-passes=export-lockgraph", "-disable-output", str(args.bitcode)],
                capture_output=True, text=True, check=True, timeout=args.analysis_timeout)
            sys.stderr.write(analysis.stderr)
            model = json.loads(analysis.stdout)
        report = run(model, args.z3, args.timeout_ms, args.smt_dir)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print(f"LockGraph verification incomplete: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    if report["summary"]["UNKNOWN"]:
        return 2
    return 1 if report["summary"]["SAT"] else 0


if __name__ == "__main__":
    sys.exit(main())
