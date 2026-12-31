// SPDX-License-Identifier: GPL-3.0-only
#include "locks.h"

void acquire_ab() {
    pthread_mutex_lock(&A);
    pthread_mutex_lock(&B);  // A -> B
    pthread_mutex_unlock(&B);
    pthread_mutex_unlock(&A);
}
