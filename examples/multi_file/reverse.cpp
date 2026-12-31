// SPDX-License-Identifier: GPL-3.0-only
// Intentionally unsafe: analyse the bitcode; do not execute this example.
#include "locks.h"

void* worker(void*) {
    pthread_mutex_lock(&B);
    pthread_mutex_lock(&A);  // B -> A, closing the cross-file cycle
    pthread_mutex_unlock(&A);
    pthread_mutex_unlock(&B);
    return nullptr;
}
