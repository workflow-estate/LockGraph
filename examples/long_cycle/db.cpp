// SPDX-License-Identifier: GPL-3.0-only
// Intentionally unsafe when combined with the other acquisition paths.
#include "locks.h"

void* acquire_db(void*) {
    pthread_mutex_lock(&D);
    pthread_mutex_lock(&B);  // D -> B
    pthread_mutex_unlock(&B);
    pthread_mutex_unlock(&D);
    return nullptr;
}
