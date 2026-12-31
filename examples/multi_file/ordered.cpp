// SPDX-License-Identifier: GPL-3.0-only
// Alternative to reverse.cpp: link exactly one definition of worker().
#include "locks.h"

void* worker(void*) {
    acquire_ab();  // Both threads use A -> B, including a cross-file call.
    return nullptr;
}
