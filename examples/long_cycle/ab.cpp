// SPDX-License-Identifier: GPL-3.0-only
// Intentionally unsafe when combined with the other acquisition paths.
#include "locks.h"

void* acquire_ab(void*) {
    pthread_mutex_lock(&A);
    pthread_mutex_lock(&B);  // A -> B
    pthread_mutex_unlock(&B);
    pthread_mutex_unlock(&A);
    return nullptr;
}
