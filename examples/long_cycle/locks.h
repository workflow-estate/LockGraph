// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include <pthread.h>

extern pthread_mutex_t A, B, C, D;
void* acquire_ab(void*);
void* acquire_bc(void*);
void* acquire_cd(void*);
void* acquire_db(void*);
