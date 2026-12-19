# SPDX-License-Identifier: GPL-3.0-only
"""LLVM extraction + standalone Z3 verification, without running C++ fixtures."""
import json
import pathlib
import subprocess
import sys
import tempfile

clang, opt, plugin, z3 = sys.argv[1:]
verify = pathlib.Path(__file__).resolve().parents[1] / "tools" / "verify.py"
prefix = """
#include <pthread.h>
pthread_mutex_t A = PTHREAD_MUTEX_INITIALIZER;
pthread_mutex_t B = PTHREAD_MUTEX_INITIALIZER;
pthread_mutex_t G = PTHREAD_MUTEX_INITIALIZER;
"""
ab = "pthread_mutex_lock(&A); pthread_mutex_lock(&B);"
ba = "pthread_mutex_lock(&B); pthread_mutex_lock(&A);"
gate = "pthread_mutex_lock(&G);"
cases = {
    "inversion": ("void a() {" + ab + "} void b() {" + ba + "}", "SAT", 1),
    "gate": ("void a() {" + gate + ab + "} void b() {" + gate + ba + "}", "UNSAT", 0),
    "alternative": ("void a() {" + gate + ab + "} void b() {" + gate + ba
                    + "} void c() {" + ab + "}", "SAT", 1),
    "self": ("void a() {pthread_mutex_lock(&A); pthread_mutex_lock(&A);}", "SAT", 1),
}
with tempfile.TemporaryDirectory() as tmp:
    root = pathlib.Path(tmp)
    for name, (source, status, exit_code) in cases.items():
        cpp, bc = root / (name + ".cpp"), root / (name + ".bc")
        cpp.write_text(prefix + source)
        subprocess.run([clang, "-std=c++17", "-pthread", "-O1", "-g",
                        "-emit-llvm", "-c", str(cpp), "-o", str(bc)], check=True)
        r = subprocess.run([sys.executable, str(verify), "--bitcode", str(bc),
                            "--opt", opt, "--plugin", plugin, "--z3", z3],
                           capture_output=True, text=True)
        assert r.returncode == exit_code, r.stderr + r.stdout
        report = json.loads(r.stdout)
        assert report["summary"][status] == 1, report
        assert not report["deadlock_freedom_proven"], report
        print("PASS", name, status)
