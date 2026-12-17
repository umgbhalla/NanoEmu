/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef NANO7_BOOTDISK_H
#define NANO7_BOOTDISK_H

#include "exec/memory.h"

void nano7_bootdisk_attach(MemoryRegion *parent, const char *image);

#endif
