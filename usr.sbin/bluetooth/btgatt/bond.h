/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */
#ifndef _BTGATT_BOND_H_
#define _BTGATT_BOND_H_

#include <stdbool.h>

enum bond_operation {
	BOND_PAIR,
	BOND_CONNECT,
	BOND_FORGET,
	BOND_LOOKUP,
	BOND_CONTROLLER_ADD,
	BOND_CONTROLLER_REMOVE
};

/* Returns an SMP socket keeping the encrypted ACL connection alive.
 * BOND_FORGET and BOND_LOOKUP return zero without connecting. The optional
 * identity name contains only the adapter/peer address record identifier. */
int btgatt_bond(const char *, const struct sockaddr_l2cap *, const bdaddr_t *,
    enum bond_operation, bool, unsigned int, uint16_t *, char [48]);
int btgatt_audio_lock(const char *);

#endif
