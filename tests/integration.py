"""Compile fixtures to LLVM bitcode; run the analysis, never the programs."""
import pathlib
import subprocess
import sys
import tempfile

clang, opt, plugin = sys.argv[1:]
prefix = """
#include <pthread.h>
pthread_mutex_t A = PTHREAD_MUTEX_INITIALIZER;
pthread_mutex_t B = PTHREAD_MUTEX_INITIALIZER;
pthread_mutex_t C = PTHREAD_MUTEX_INITIALIZER;
"""
cases = {
    "inversion": (prefix + """
void* worker(void*) {
    pthread_mutex_lock(&B);
    pthread_mutex_lock(&A);
    pthread_mutex_unlock(&A);
    pthread_mutex_unlock(&B);
    return nullptr;
}
int main() {
    pthread_t t;
    pthread_create(&t, nullptr, worker, nullptr);
    pthread_mutex_lock(&A);
    pthread_mutex_lock(&B);
    pthread_mutex_unlock(&B);
    pthread_mutex_unlock(&A);
    pthread_join(t, nullptr);
}
""", True, ["@A -> @B -> @A", "pthread:"]),
    "ordered": (prefix + """
void* worker(void*) {
    pthread_mutex_lock(&A);
    pthread_mutex_lock(&B);
    pthread_mutex_unlock(&B);
    pthread_mutex_unlock(&A);
    return nullptr;
}
int main() {
    pthread_t t;
    pthread_create(&t, nullptr, worker, nullptr);
    worker(nullptr);
    pthread_join(t, nullptr);
}
""", False, ["1 dependencies"]),
    "three_locks": (prefix + """
void first() { pthread_mutex_lock(&A); pthread_mutex_lock(&B); }
void second() { pthread_mutex_lock(&B); pthread_mutex_lock(&C); }
void third() { pthread_mutex_lock(&C); pthread_mutex_lock(&A); }
""", True, ["@A -> @B -> @C -> @A"]),
    "interprocedural": (prefix + """
__attribute__((noinline)) void lock(pthread_mutex_t* m) { pthread_mutex_lock(m); }
__attribute__((noinline)) void unlock(pthread_mutex_t* m) { pthread_mutex_unlock(m); }
void first() { lock(&A); lock(&B); unlock(&B); unlock(&A); }
void second() { lock(&B); lock(&A); unlock(&A); unlock(&B); }
""", True, ["@A -> @B -> @A"]),
    "branches": (prefix + """
void first(bool flag) {
    if (flag) pthread_mutex_lock(&A);
    else pthread_mutex_lock(&B);
}
""", False, ["0 dependencies"]),
    "release": (prefix + """
void first() {
    pthread_mutex_lock(&A);
    pthread_mutex_unlock(&A);
    pthread_mutex_lock(&B);
    pthread_mutex_unlock(&B);
}
void second() { pthread_mutex_lock(&B); pthread_mutex_lock(&A); }
""", False, ["1 dependencies"]),
    "self": (prefix + """
void first() { pthread_mutex_lock(&A); pthread_mutex_lock(&A); }
""", True, ["@A -> @A"]),
    "cpp_raii": ("""
#include <mutex>
std::mutex A, B;
void first() { std::lock_guard<std::mutex> a(A); std::lock_guard<std::mutex> b(B); }
void second() { std::lock_guard<std::mutex> b(B); std::lock_guard<std::mutex> a(A); }
""", True, ["potential deadlock"]),
    "unresolved": ("""
#include <pthread.h>
void first(pthread_mutex_t* m) { pthread_mutex_lock(m); }
""", False, ["unresolved mutex"]),
}
with tempfile.TemporaryDirectory() as tmp:
    root = pathlib.Path(tmp)
    for name, (source, expected, fragments) in cases.items():
        cpp, bc = root / (name + ".cpp"), root / (name + ".bc")
        cpp.write_text(source)
        subprocess.run([clang, "-std=c++17", "-pthread", "-O1", "-g",
                        "-emit-llvm", "-c", str(cpp), "-o", str(bc)], check=True)
        result = subprocess.run([opt, "-load-pass-plugin=" + plugin,
                                 "-passes=detect-deadlock", "-disable-output", str(bc)],
                                capture_output=True, text=True, check=True)
        report = result.stderr
        if ("LockGraph: potential deadlock:" in report) != expected or any(
            fragment not in report for fragment in fragments
        ):
            raise AssertionError(f"{name}: unexpected report:\n{report}")
        print("PASS", name)
