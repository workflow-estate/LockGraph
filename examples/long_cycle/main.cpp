// SPDX-License-Identifier: GPL-3.0-only
// Intentionally unsafe: analyse the bitcode; do not execute this example.
#include "locks.h"

int main() {
    pthread_t ab, bc, cd, db;
    pthread_create(&ab, nullptr, acquire_ab, nullptr);
    pthread_create(&bc, nullptr, acquire_bc, nullptr);
    pthread_create(&cd, nullptr, acquire_cd, nullptr);
    pthread_create(&db, nullptr, acquire_db, nullptr);
    pthread_join(ab, nullptr);
    pthread_join(bc, nullptr);
    pthread_join(cd, nullptr);
    pthread_join(db, nullptr);
}
