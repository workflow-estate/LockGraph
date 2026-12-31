// SPDX-License-Identifier: GPL-3.0-only
// Intentionally unsafe when combined with the other acquisition paths.
#include "locks.h"

void* acquire_cd(void*) {
    pthread_mutex_lock(&C);
    pthread_mutex_lock(&D);  // C -> D
    pthread_mutex_unlock(&D);
    pthread_mutex_unlock(&C);
    return nullptr;
}
