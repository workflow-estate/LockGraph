# LockGraph

An experimental hybrid static analysis and SMT-based verification engine for C/C++ lock dependencies. An LLVM pass finds potential lock-order cycles; an optional Z3 verifier tests whether the recorded locksets can coexist under exclusive mutex ownership. No LLM, runtime instrumentation, or source annotations are required.

## Build

LLVM/Clang 18+ (matching major version), CMake 3.20+, C++17 and Python 3 for integration tests. LLVM 18 is the CI target.

### Linux

```bash
sudo apt install llvm-18-dev clang-18 cmake ninja-build z3
cmake -S . -B build -G Ninja -DLLVM_DIR="$(llvm-config-18 --cmakedir)"
cmake --build build
ctest --test-dir build --output-on-failure
```

### macOS

Install the Xcode Command Line Tools, then Homebrew LLVM, CMake and Z3. Homebrew LLVM is keg-only; put its `bin` directory on `PATH` so `llvm-config`, `clang++` and `opt` come from that toolchain. Use the same LLVM major version for the plugin, `clang++` and `opt`. CMake uses the default generator (Unix Makefiles). If `build` was previously configured with another generator such as Ninja, remove that directory before reconfiguring.

```bash
brew install llvm cmake z3
export PATH="$(brew --prefix llvm)/bin:$PATH"
cmake -S . -B build -DLLVM_DIR="$(llvm-config --cmakedir)"
cmake --build build
ctest --test-dir build --output-on-failure
```

The plugin is `build/LockGraph.dylib`. To match CI, install `llvm@18` and use `$(brew --prefix llvm@18)` in the `PATH` export.

## Analyze

```bash
clang++-18 -O1 -g -pthread -emit-llvm -c examples/inversion.cpp -o inversion.bc
opt-18 -load-pass-plugin=./build/LockGraph.so -passes=detect-deadlock -disable-output inversion.bc
```

On macOS with Homebrew LLVM on `PATH`:

```bash
clang++ -O1 -g -pthread -emit-llvm -c examples/inversion.cpp -o inversion.bc
opt -load-pass-plugin=./build/LockGraph.dylib -passes=detect-deadlock -disable-output inversion.bc
```

The plugin filename may differ depending on your platform and LLVM build; use the actual generated shared library. The example is intentionally unsafe: do not execute it.

Example diagnostic (source locations omitted here):

```text
LockGraph: potential deadlock: @A -> @B -> @A
  @A -> @B [main, main] ...
  @B -> @A [pthread:_Z6workerPv, _Z6workerPv] ...
LockGraph: 2 locks, 2 dependencies, 1 cycle witness(es), ... analysis limitation(s)
LockGraph: heuristic analysis; no proof of deadlock freedom.
```

For multiple translation units, compile each to bitcode with the same Clang version and combine with llvm-link before running opt. Use optimization level -O1 to expose common C++ RAII lock operations; higher optimization levels may obscure source structure. Compile only code you are authorized to analyze.

## Multiple source files and longer cycles

LockGraph analyzes one LLVM module per invocation. Compile each C++ translation
unit separately, then combine its bitcode with `llvm-link` before analysis.
Headers are included by the compiler; do not compile them as separate modules.
Use the same LLVM major version, target, include paths and preprocessor settings
throughout. A native executable is not needed.

The repository includes these multi-file examples:

| Example | Sources | Dependencies after linking | Expected result |
| --- | --- | --- | --- |
| Cross-file inversion | `examples/multi_file/{locks,main,forward,reverse}.cpp` | `A → B`, `B → A` | Cycle `A → B → A`; SMT SAT |
| Consistent ordering | Replace `reverse.cpp` above with `ordered.cpp` | Both threads use `A → B` | No candidate cycle; not a general safety proof |
| Longer cycle with an incoming dependency | `examples/long_cycle/{locks,main,ab,bc,cd,db}.cpp` | `A → B → C → D → B` | Cycle `B → C → D → B`; SMT SAT |

**The inversion and longer-cycle examples are intentionally unsafe. Compile and
analyze their bitcode; do not execute them.** The tests never execute these programs.

### Select the toolchain

From the repository root, after building the plugin, select tools matching the
LLVM version used for the build. On Linux with LLVM 18:

```bash
LOCKGRAPH_CLANGXX=clang++-18
LOCKGRAPH_LLVM_LINK=llvm-link-18
LOCKGRAPH_OPT=opt-18
LOCKGRAPH_PLUGIN=./build/LockGraph.so
```

On macOS with Homebrew LLVM on `PATH` as described above:

```bash
LOCKGRAPH_CLANGXX=clang++
LOCKGRAPH_LLVM_LINK=llvm-link
LOCKGRAPH_OPT=opt
LOCKGRAPH_PLUGIN=./build/LockGraph.dylib
```

Use the actual plugin filename produced by your build if it differs.

### Cross-file inversion and ordered control

`locks.h` declares the shared mutexes with `extern`; `locks.cpp` defines them
once. `main.cpp` starts a worker and calls `acquire_ab()` from `forward.cpp`.
`reverse.cpp` defines the worker's opposite acquisition order. Separate-file
analysis sees only part of the graph; linking makes both directions and the
cross-file function bodies available to one analysis.

```bash
mkdir -p build/examples/multi_file
for source in locks main forward reverse; do
  "$LOCKGRAPH_CLANGXX" -std=c++17 -O1 -g -pthread -emit-llvm -c \
    "examples/multi_file/$source.cpp" \
    -o "build/examples/multi_file/$source.bc"
done
"$LOCKGRAPH_LLVM_LINK" \
  build/examples/multi_file/locks.bc build/examples/multi_file/main.bc \
  build/examples/multi_file/forward.bc build/examples/multi_file/reverse.bc \
  -o build/examples/multi_file/inversion.bc
"$LOCKGRAPH_OPT" -load-pass-plugin="$LOCKGRAPH_PLUGIN" \
  -passes=detect-deadlock -disable-output build/examples/multi_file/inversion.bc
```

Expected diagnostic: `LockGraph: potential deadlock: @A -> @B -> @A`.

For the ordered control, use `ordered.cpp` instead of `reverse.cpp`:

```bash
"$LOCKGRAPH_CLANGXX" -std=c++17 -O1 -g -pthread -emit-llvm -c \
  examples/multi_file/ordered.cpp -o build/examples/multi_file/ordered.bc
"$LOCKGRAPH_LLVM_LINK" \
  build/examples/multi_file/locks.bc build/examples/multi_file/main.bc \
  build/examples/multi_file/forward.bc build/examples/multi_file/ordered.bc \
  -o build/examples/multi_file/ordered-program.bc
"$LOCKGRAPH_OPT" -load-pass-plugin="$LOCKGRAPH_PLUGIN" \
  -passes=detect-deadlock -disable-output build/examples/multi_file/ordered-program.bc
```

Both worker alternatives define `worker()`: link exactly one of `reverse.bc` or
`ordered.bc`, never both. Link the explicit input list, rather than a wildcard
that could accidentally include a previously linked output module.

### A → B → C → D → B

Four worker functions in separate files each acquire one pair of mutexes, then
release them in reverse order:

| Source | Held mutex when requesting the next mutex | Recorded edge |
| --- | --- | --- |
| `ab.cpp` | A, requesting B | `A → B` |
| `bc.cpp` | B, requesting C | `B → C` |
| `cd.cpp` | C, requesting D | `C → D` |
| `db.cpp` | D, requesting B | `D → B` |

```mermaid
flowchart LR
    A --> B
    B --> C
    C --> D
    D --> B
```

The cycle starts and ends at B: **B → C → D → B**. A leads into the cycle and
is not a participant in the cycle witness. The DFS tracks its active path, so a
back edge to B extracts the suffix beginning at B, not the entire path from A.
The existing graph algorithm supports cycles longer than two locks; this example
and the regression tests exercise that behavior without changing the detector.

```bash
mkdir -p build/examples/long_cycle
for source in locks main ab bc cd db; do
  "$LOCKGRAPH_CLANGXX" -std=c++17 -O1 -g -pthread -emit-llvm -c \
    "examples/long_cycle/$source.cpp" \
    -o "build/examples/long_cycle/$source.bc"
done
"$LOCKGRAPH_LLVM_LINK" \
  build/examples/long_cycle/locks.bc build/examples/long_cycle/main.bc \
  build/examples/long_cycle/ab.bc build/examples/long_cycle/bc.bc \
  build/examples/long_cycle/cd.bc build/examples/long_cycle/db.bc \
  -o build/examples/long_cycle/program.bc
"$LOCKGRAPH_OPT" -load-pass-plugin="$LOCKGRAPH_PLUGIN" \
  -passes=detect-deadlock -disable-output build/examples/long_cycle/program.bc
```

Expected diagnostic: `LockGraph: potential deadlock: @B -> @C -> @D -> @B`.
There are four dependencies in the complete graph, but three edges in the cycle.

To refine this candidate with Z3:

```bash
python3 tools/verify.py --bitcode build/examples/long_cycle/program.bc \
  --opt "$LOCKGRAPH_OPT" --plugin "$LOCKGRAPH_PLUGIN" \
  --smt-dir build/examples/long_cycle/smt
```

The expected report contains one SAT candidate and three abstract waiting
participants: B's owner requests C, C's owner requests D, and D's owner requests B.
The verifier exits with code **1** for this SAT finding; that is the documented
finding status, not a command failure. SAT still describes compatible ownership
in the exported model, not proof of a reachable runtime schedule.

This dependency graph combines acquisition paths from different workers. If a
*single* thread instead holds A, B, C and D and requests B again without releasing
it, LockGraph also records a `B → B` self-dependency and edges from the other held
locks. Nonrecursive mutex reacquisition is a different case from the three-worker
cycle illustrated here.

Each individual module in these fixtures is acyclic. The `multi_file_integration`
CTest compiles the real examples, verifies that the cycle appears after linking,
checks source-linked acquisition evidence and the ordered control, and runs the
SMT path when Z3 is installed. Library code available only as native machine code
remains opaque; linking the available bitcode does not remove that limitation.

## Hybrid verification (v0.2)

Install the Z3 command-line solver (Ubuntu: `sudo apt install z3`; macOS: `brew install z3`). The verifier uses
Python 3 standard library only and invokes a local solver, not a network service.

```bash
python3 tools/verify.py --bitcode inversion.bc --opt opt-18 \
  --plugin build/LockGraph.so --smt-dir verification
```

On macOS, pass `--opt opt` and `--plugin build/LockGraph.dylib`.

The original `detect-deadlock` pass is unchanged as a standalone static diagnostic.
To inspect or archive the input model and rerun verification independently:

```bash
opt-18 -load-pass-plugin=./build/LockGraph.so -passes=export-lockgraph \
  -disable-output inversion.bc > lockgraph-model.json
python3 tools/verify.py --model lockgraph-model.json --smt-dir verification
z3 verification/cycle-0000.smt2
```

On macOS, use `opt` and `./build/LockGraph.dylib` for the export step.

### Verification contract

For a simple cycle L₀ → L₁ → ... → L₀, construct one abstract waiting participant
per edge. Each chooses one recorded acquisition witness (an integer SMT variable).
The source lock must be held by that witness; the next participant owns its
requested lock. For each mutex, assert that at most one distinct participant
holds it. A self-edge models a nonrecursive mutex reacquisition by one participant.
The formula is quantifier-free linear integer arithmetic (QF_LIA).

| Status | Interpretation |
| --- | --- |
| SAT | The solver found a simultaneous exclusive-ownership assignment. A source-linked witness identifies each participant's held locks and requested lock. This is **not** a demonstrated executable schedule. |
| UNSAT | No combination of the recorded witnesses can simultaneously hold the required locksets under this model. This refutes only this exported candidate model, not all program deadlocks. |
| UNKNOWN | Solver missing, timeout, evidence budget exceeded, or incomplete solver result. |

Example: if both A → B and B → A acquisitions require outer mutex G, then both
participants would have to hold G simultaneously, contradicting exclusivity.
The model is UNSAT. If an alternative observed A → B path does not hold G, then
the candidate is SAT again. The SMT layer examines all recorded alternatives.

The JSON report records the model version, solver version, per-query timeout,
analysis limitations, candidate statuses and SAT witnesses. Exit codes: 1 if at
least one candidate is SAT and none is UNKNOWN; 2 if any candidate is UNKNOWN or
analysis/input fails; 0 otherwise (including no candidates). Exit 0 **never proves
deadlock freedom**. Use `--timeout-ms` to change the per-query solver budget;
`--analysis-timeout` bounds the LLVM subprocess. Each formula is capped at
10,000 evidence alternatives and 100,000 held-lock memberships; exceeding a cap
yields UNKNOWN rather than discarding evidence.

The abstraction assumes exclusive, nonrecursive, blocking mutexes with the
identity and held sets supplied by the static pass. It does not yet encode SSA
branch conditions, creation/join ordering, scheduling, weak memory, lock API
failure, or dynamic aliases. Root labels are descriptive and do not prove
distinct runtime threads. Unsupported or incomplete analysis can hide evidence;
an UNSAT result must not silently suppress static diagnostics. DFS is not
exhaustive over elementary cycles. The verifier never claims whole-program proof.

### Tests

```bash
python3 tests/verify_tests.py z3
ctest --test-dir build --output-on-failure
```

CI installs LLVM 18 and Z3 and tests the full extraction/refinement pipeline,
including a genuine inversion, a gate-protected inversion, alternative evidence,
nonrecursive self-acquisition, and multi-file inversion/ordered/long-cycle examples. The regression programs are compiled, not
executed.

## Analysis

1. Discover direct pthread start routines and main; scan remaining functions as unknown-context roots to cover library code and some C++ thread functions.
2. Walk each control-flow graph with a worklist of distinct held-lock sets, revisiting loops until states repeat or a budget is reached.
3. Follow direct calls with context-specific lock argument bindings and propagate possible return locksets.
4. Resolve shared globals and constant-offset fields, including those passed as direct pointer arguments.
5. At each blocking acquisition of B with A held, add A → B and retain distinct evidence alternatives, including the complete observed held-lock set, source location and analysis context.
6. Run directed DFS to report a cycle witness for each encountered back edge, including self-edges.

The pass preserves the input IR. Diagnostics are on stderr and do not alter the opt exit code. It is a bug-finding heuristic, not a formal proof. DFS finds cycle witnesses, not an exhaustive list of every elementary cycle. The graph is deterministic and can be tested without LLVM:

```bash
cmake -S . -B build -DLOCKGRAPH_BUILD_PLUGIN=OFF
cmake --build build
ctest --test-dir build --output-on-failure
```

## Scope and limitations (v0.2)

- Models ordinary nonrecursive pthread mutex lock/unlock and common std::mutex lock/unlock ABI symbols. Typical inlined RAII is supported when its IR exposes these operations.
- The implementation assumes blocking lock acquisition succeeds; return-code-dependent locking, recursive mutexes, try-lock, condition variables, shared mutexes, and atomic multi-lock acquisition are not modeled.
- Global/constant-offset/argument lock identity only. Heap objects, stack locks, nonconstant GEPs, pointer loads, PHI/select aliases and indirect calls are not resolved. Global aliases may also be missed.
- Branches are separated by lockset but predicates are not solved. A graph cycle can combine mutually exclusive or sequential paths. No may-happen-in-parallel or happens-before proof yet; labels are observed roots, not proof of distinct live threads.
- External calls are treated as lock-neutral and listed as limitations; opaque libraries may hide lock effects. Exception unwinds conservatively use the incoming lockset; exceptional partial effects are not modeled.
- Recursive calls use an explicit cutoff; each root has a 20,000-block-state budget and a 16-function depth limit. All distinct observed witnesses per edge are retained; the original static diagnostic displays the first.
- Each invocation analyzes the supplied LLVM module only. C++ thread creation via opaque library internals is not explicitly resolved.
- Warnings can be false positives or false negatives. No warnings does not establish deadlock freedom.

## Roadmap

- Improve pointer/alias resolution, RAII semantics and interprocedural summaries.
- Model thread lifecycle and synchronization to exclude impossible cycles.
- Extend SMT refinement with SSA path predicates, alias constraints, and bounded event scheduling.
- Extend the JSON evidence/report format with SARIF and SysVerify integration.
- Benchmark against existing static and dynamic tools and real-world concurrency fixtures.

## License

GPL-3.0; see the repository LICENSE.
