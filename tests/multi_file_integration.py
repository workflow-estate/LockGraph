# SPDX-License-Identifier: GPL-3.0-only
"""Compile/link real multi-file examples and check static/SMT results.

Never link or execute a native fixture binary: these programs can deadlock.
"""
import json
import pathlib
import subprocess
import sys
import tempfile

clang, opt, llvm_link, plugin = sys.argv[1:5]
z3 = sys.argv[5] if len(sys.argv) > 5 else None
repo = pathlib.Path(__file__).resolve().parents[1]


def execute(args):
    return subprocess.run(args, capture_output=True, text=True, timeout=60, check=True)


def analyze(bitcode):
    result = execute([opt, "-load-pass-plugin=" + plugin,
                      "-passes=export-lockgraph", "-disable-output", str(bitcode)])
    return json.loads(result.stdout), result.stderr


cases = [
    ("inversion", "multi_file", ["locks", "main", "forward", "reverse"],
     ["@A", "@B", "@A"], {("@A", "@B"), ("@B", "@A")}),
    ("ordered", "multi_file", ["locks", "main", "forward", "ordered"],
     None, {("@A", "@B")}),
    ("long_cycle", "long_cycle", ["locks", "main", "ab", "bc", "cd", "db"],
     ["@B", "@C", "@D", "@B"],
     {("@A", "@B"), ("@B", "@C"), ("@C", "@D"), ("@D", "@B")}),
]

with tempfile.TemporaryDirectory() as tmp:
    work = pathlib.Path(tmp)
    for name, directory, sources, expected_cycle, expected_edges in cases:
        objects = []
        for source in sources:
            bc = work / f"{name}-{source}.bc"
            execute([clang, "-std=c++17", "-pthread", "-O1", "-g", "-emit-llvm",
                     "-c", str(repo / "examples" / directory / (source + ".cpp")),
                     "-o", str(bc)])
            # Every individual module lacks the cycle: linking is essential.
            model, report = analyze(bc)
            assert not model["candidates"], (name, source, report)
            objects.append(str(bc))

        linked = work / (name + ".bc")
        execute([llvm_link, *objects, "-o", str(linked)])
        model, report = analyze(linked)
        edge_count = len(expected_edges)
        assert f"{edge_count} dependencies" in report, (name, report)
        if expected_cycle is None:
            assert not model["candidates"], (name, model)
            assert "potential deadlock" not in report, report
        else:
            assert [c["cycle"] for c in model["candidates"]] == [expected_cycle], model
            candidate = model["candidates"][0]
            assert all((a, b) in expected_edges for a, b in
                       zip(expected_cycle, expected_cycle[1:])), candidate
            # All cycle edges retain source-linked, thread-root evidence after linking.
            expected_files = (["forward.cpp", "reverse.cpp"] if name == "inversion"
                              else ["bc.cpp", "cd.cpp", "db.cpp"])
            for source, rows, filename in zip(expected_cycle, candidate["alternatives"],
                                              expected_files):
                assert any(e["held"] == [source]
                           and e["root"].startswith(("main", "pthread:"))
                           and filename in e["location"] for e in rows), rows
            assert " -> ".join(expected_cycle) in report, report
        print("PASS", name, "individual modules acyclic; linked result correct")

        if z3:
            # Exercise the documented --bitcode path, not only a hand-built JSON model.
            result = subprocess.run(
                [sys.executable, str(repo / "tools" / "verify.py"),
                 "--bitcode", str(linked), "--opt", opt, "--plugin", plugin,
                 "--z3", z3, "--smt-dir", str(work / (name + "-smt"))],
                capture_output=True, text=True, timeout=90)
            assert result.returncode == (1 if expected_cycle else 0), result.stderr + result.stdout
            verified = json.loads(result.stdout)
            assert verified["summary"] == {
                "SAT": 1 if expected_cycle else 0, "UNSAT": 0, "UNKNOWN": 0
            }, verified
            assert verified["deadlock_freedom_proven"] is False, verified
            if expected_cycle:
                assert verified["results"][0]["cycle"] == expected_cycle, verified
                assert len(verified["results"][0]["witness"]) == len(expected_cycle) - 1
            print("PASS", name, "hybrid result", verified["summary"])
