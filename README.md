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
and nonrecursive self-acquisition. The regression programs are compiled, not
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
