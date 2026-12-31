// SPDX-License-Identifier: GPL-3.0-only
// Intentionally unsafe when combined with the other acquisition paths.
#include "locks.h"

void* acquire_bc(void*) {
    pthread_mutex_lock(&B);
    pthread_mutex_lock(&C);  // B -> C
    pthread_mutex_unlock(&C);
    pthread_mutex_unlock(&B);
    return nullptr;
}
