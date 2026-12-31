// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include <pthread.h>

extern pthread_mutex_t A;
extern pthread_mutex_t B;
void acquire_ab();
void* worker(void*);
