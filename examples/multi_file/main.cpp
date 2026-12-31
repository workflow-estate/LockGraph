// SPDX-License-Identifier: GPL-3.0-only
// Analysis fixture: compile to bitcode; do not execute the unsafe variant.
#include "locks.h"

int main() {
    pthread_t thread;
    pthread_create(&thread, nullptr, worker, nullptr);
    acquire_ab();
    pthread_join(thread, nullptr);
}
