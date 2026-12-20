/*
 * Private, disposable block image for the assisted RetailOS launcher.
 * The launcher replaces its build-specific block calls with this MMIO ABI.
 * This device does not implement the NAND controller or its flash translation.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
#include "qemu/osdep.h"
#include "qemu/error-report.h"
#include "qemu/units.h"
#include "exec/address-spaces.h"
#include "nano7_bootdisk.h"
#include "nano7_clock.h"
#include "qemu/cutils.h"

#define SECTOR_BYTES 4096
#define MAX_SECTORS_PER_IO 512
#define DISK_RAM_BASE 0x08000000u
#define DISK_RAM_END  0x0c000000u
#define GEOMETRY_ADDR 0x0891c7d0u

typedef struct Nano7BootDisk {
    MemoryRegion io;
    int fd;
    bool trace;
    uint32_t sectors;
    uint32_t lba, count, addr, status;
    uint64_t reads, writes, bytes, charged_us;
    unsigned read_us;
    int64_t ready_ns;
} Nano7BootDisk;

static Nano7BootDisk *bootdisk_singleton;

static void bootdisk_report(void)
{
    Nano7BootDisk *s = bootdisk_singleton;

    fprintf(stderr, "[nano7-bootdisk] reads=%" PRIu64 " writes=%" PRIu64
            " bytes=%" PRIu64 "\n", s->reads, s->writes, s->bytes);
    if (s->read_us) {
        fprintf(stderr, "[nano7-bootdisk] %u us/sector, %" PRIu64
                " us charged to reads\n", s->read_us, s->charged_us);
    }
    close(s->fd);
}

static uint32_t bootdisk_command(Nano7BootDisk *s, uint32_t command)
{
    if (command == 1) {
        uint32_t geometry[] = {
            cpu_to_le32(1), cpu_to_le32(s->sectors), cpu_to_le32(SECTOR_BYTES),
        };

        return address_space_write(&address_space_memory, GEOMETRY_ADDR,
                                   MEMTXATTRS_UNSPECIFIED, geometry,
                                   sizeof(geometry)) == MEMTX_OK ? 0 : 1;
    }
    if (command != 2 && command != 3) {
        return 1;
    }

    uint64_t bytes = (uint64_t)s->count * SECTOR_BYTES;
    uint32_t addr = s->addr & 0x7fffffff;
    off_t offset = (off_t)s->lba * SECTOR_BYTES;
    g_autofree uint8_t *page = NULL;
    ssize_t result;

    if (s->lba > s->sectors || s->count > s->sectors - s->lba ||
        s->count > MAX_SECTORS_PER_IO || addr < DISK_RAM_BASE ||
        addr >= DISK_RAM_END || bytes > DISK_RAM_END - addr) {
        fprintf(stderr, "[nano7-bootdisk] invalid block request\n");
        return 1;
    }
    if (!bytes) {
        return 0;
    }
    if (s->trace) {
        fprintf(stderr, "[nano7-bootdisk] %s lba=0x%08" PRIx32 " count=%" PRIu32 "\n",
                command == 2 ? "read" : "write", s->lba, s->count);
    }
    page = g_malloc(bytes);
    if (command == 2) {
        result = RETRY_ON_EINTR(pread(s->fd, page, bytes, offset));
        if (result != bytes ||
            address_space_write(&address_space_memory, addr,
                                MEMTXATTRS_UNSPECIFIED, page, bytes) != MEMTX_OK) {
            return 1;
        }
        s->reads++;
        /* Charge the assisted FAT volume only, not firmware staging. */
        if (s->read_us && s->lba >= 0xc07f) {
            uint64_t cost = (uint64_t)s->count * s->read_us;
            s->ready_ns = nano7_now_ns() + cost * 1000;
            s->charged_us += cost;
        }
    } else {
        if (address_space_read(&address_space_memory, addr,
                               MEMTXATTRS_UNSPECIFIED, page, bytes) != MEMTX_OK) {
            return 1;
        }
        result = RETRY_ON_EINTR(pwrite(s->fd, page, bytes, offset));
        if (result != bytes) {
            return 1;
        }
        s->writes++;
    }
    s->bytes += bytes;
    return 0;
}

static uint64_t bootdisk_read(void *opaque, hwaddr off, unsigned size)
{
    Nano7BootDisk *s = opaque;

    if (off == 0 && s->ready_ns && nano7_now_ns() < s->ready_ns) {
        return 2;
    }
    return off == 0 ? s->status : 0;
}

static void bootdisk_write(void *opaque, hwaddr off, uint64_t value,
                           unsigned size)
{
    Nano7BootDisk *s = opaque;

    switch (off) {
    case 0:
        s->ready_ns = 0;
        s->status = bootdisk_command(s, value);
        break;
    case 4: s->lba = value; break;
    case 8: s->count = value; break;
    case 12: s->addr = value; break;
    }
}

static const MemoryRegionOps bootdisk_ops = {
    .read = bootdisk_read,
    .write = bootdisk_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

void nano7_bootdisk_attach(MemoryRegion *parent, const char *image)
{
    Nano7BootDisk *s = g_new0(Nano7BootDisk, 1);
    struct stat st;

    const char *delay = getenv("NANO7_READ_US");
    if (delay && (qemu_strtoui(delay, NULL, 10, &s->read_us) ||
                  s->read_us > 100000)) {
        error_report("NANO7_READ_US must be 0..100000 per 4 KiB");
        exit(EXIT_FAILURE);
    }
    s->fd = open(image, O_RDWR | O_CLOEXEC);
    if (s->fd < 0 || fstat(s->fd, &st) < 0 || !S_ISREG(st.st_mode) ||
        st.st_size <= 0 || st.st_size % SECTOR_BYTES ||
        st.st_size / SECTOR_BYTES > UINT32_MAX) {
        error_report("nano7: cannot open the assisted block image '%s'", image);
        exit(EXIT_FAILURE);
    }
    s->sectors = st.st_size / SECTOR_BYTES;
    s->trace = getenv("NANO7_BOOTDISK_TRACE") != NULL;
    bootdisk_singleton = s;
    atexit(bootdisk_report);
    memory_region_init_io(&s->io, NULL, &bootdisk_ops, s, "nano7.bootdisk", 16);
    memory_region_add_subregion_overlap(parent, 0x38a00f00, &s->io, 1);
}
