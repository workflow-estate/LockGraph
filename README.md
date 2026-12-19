# LockGraph

An experimental, deterministic LLVM pass plugin that detects potential circular lock dependencies in C/C++ programs without executing them. No LLM, runtime instrumentation, or source annotations are required.

## Build

Linux, LLVM/Clang 18+ (matching major version), CMake 3.20+, C++17 and Python 3 for integration tests. LLVM 18 is the CI target.

```bash
sudo apt install llvm-18-dev clang-18 cmake ninja-build
cmake -S . -B build -G Ninja -DLLVM_DIR="$(llvm-config-18 --cmakedir)"
cmake --build build
ctest --test-dir build --output-on-failure
```

## Analyze

```bash
clang++-18 -O1 -g -pthread -emit-llvm -c examples/inversion.cpp -o inversion.bc
opt-18 -load-pass-plugin=./build/LockGraph.so -passes=detect-deadlock -disable-output inversion.bc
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

## Analysis

1. Discover direct pthread start routines and main; scan remaining functions as unknown-context roots to cover library code and some C++ thread functions.
2. Walk each control-flow graph with a worklist of distinct held-lock sets, revisiting loops until states repeat or a budget is reached.
3. Follow direct calls with context-specific lock argument bindings and propagate possible return locksets.
4. Resolve shared globals and constant-offset fields, including those passed as direct pointer arguments.
5. At each blocking acquisition of B with A held, add A → B and retain a source location and analysis context.
6. Run directed DFS to report a cycle witness for each encountered back edge, including self-edges.

The pass preserves the input IR. Diagnostics are on stderr and do not alter the opt exit code. It is a bug-finding heuristic, not a formal proof. DFS finds cycle witnesses, not an exhaustive list of every elementary cycle. The graph is deterministic and can be tested without LLVM:

```bash
cmake -S . -B build -DLOCKGRAPH_BUILD_PLUGIN=OFF
cmake --build build
ctest --test-dir build --output-on-failure
```

## Scope and limitations (v0.1)

- Models ordinary nonrecursive pthread mutex lock/unlock and common std::mutex lock/unlock ABI symbols. Typical inlined RAII is supported when its IR exposes these operations.
- The implementation assumes blocking lock acquisition succeeds; return-code-dependent locking, recursive mutexes, try-lock, condition variables, shared mutexes, and atomic multi-lock acquisition are not modeled.
- Global/constant-offset/argument lock identity only. Heap objects, stack locks, nonconstant GEPs, pointer loads, PHI/select aliases and indirect calls are not resolved. Global aliases may also be missed.
- Branches are separated by lockset but predicates are not solved. A graph cycle can combine mutually exclusive or sequential paths. No may-happen-in-parallel or happens-before proof yet; labels are observed roots, not proof of distinct live threads.
- External calls are treated as lock-neutral and listed as limitations; opaque libraries may hide lock effects. Exception unwinds conservatively use the incoming lockset; exceptional partial effects are not modeled.
- Recursive calls use an explicit cutoff; each root has a 20,000-block-state budget and a 16-function depth limit. First witness per edge is retained.
- Each invocation analyzes the supplied LLVM module only. C++ thread creation via opaque library internals is not explicitly resolved.
- Warnings can be false positives or false negatives. No warnings does not establish deadlock freedom.

## Roadmap

- Improve pointer/alias resolution, RAII semantics and interprocedural summaries.
- Model thread lifecycle and synchronization to exclude impossible cycles.
- Add path constraints and SMT-backed feasibility checking.
- Add machine-readable (JSON/SARIF) reports and SysVerify integration.
- Benchmark against existing static and dynamic tools and real-world concurrency fixtures.

## License

GPL-3.0; see the repository LICENSE.
