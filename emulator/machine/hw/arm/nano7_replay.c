/*
 * Headless ReadAlong input and observations on absolute guest deadlines.
 * The host compiles JSON to a numeric queue before starting the vCPU.
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
#include "qemu/osdep.h"
#include "qemu/error-report.h"
#include "exec/address-spaces.h"
#include "sysemu/runstate.h"
#include "ui/input.h"
#include "nano7_clock.h"
#include "nano7_pmu.h"
#include "nano7_replay.h"
#include "nano7_ui.h"

static FILE *plan;
static QEMUTimer *timer;
static int64_t deadline_us;
static char op[16];
static unsigned a, b, c, d, e;

static void fail_replay(const char *why)
{
    error_report("nano7 replay: %s", why);
    qemu_system_shutdown_request(SHUTDOWN_CAUSE_HOST_ERROR);
}

static bool save_ring(unsigned id)
{
    uint8_t data[4112];
    uint32_t report = 0x086c9b84;
    uint32_t p = ldl_le_phys(&address_space_memory, report + 0x150);
    g_autofree char *file = g_strdup_printf("ring-%u.bin", id);

    if (ldl_le_phys(&address_space_memory, report + 0x2c) != 0x32505452 ||
        p < 0x08d00000 || p > 0x0c000000 - sizeof(data) ||
        address_space_read(&address_space_memory, p, MEMTXATTRS_UNSPECIFIED,
                           data, sizeof(data)) != MEMTX_OK) {
        return false;
    }
    return g_file_set_contents(file, (char *)data, sizeof(data), NULL);
}

static void arm_next(void)
{
    int64_t us;

    if (fscanf(plan, "%" SCNd64 " %15s %u %u %u %u %u",
               &us, op, &a, &b, &c, &d, &e) != 7 ||
        us < deadline_us || us > INT64_MAX / 1000) {
        fail_replay("invalid schedule");
        return;
    }
    deadline_us = us;
    nano7_timer_mod(timer, us * 1000);
}

static void dispatch(void *opaque)
{
    fprintf(stderr, "[nano7-replay] %" PRId64 " %" PRId64 " %s %u %u %u %u %u\n",
            deadline_us, nano7_now_ns() / 1000, op, a, b, c, d, e);
    if (!strcmp(op, "touch")) {
        qemu_input_queue_abs(NULL, INPUT_AXIS_X, a, 0, 240);
        qemu_input_queue_abs(NULL, INPUT_AXIS_Y, b, 0, 432);
        if (c != 2) {
            qemu_input_queue_btn(NULL, INPUT_BUTTON_LEFT, c != 0);
        }
        qemu_input_event_sync();
    } else if (!strcmp(op, "pair")) {
        InputMultiTouchType phase = e == 1 ? INPUT_MULTI_TOUCH_TYPE_BEGIN :
            e == 2 ? INPUT_MULTI_TOUCH_TYPE_UPDATE : INPUT_MULTI_TOUCH_TYPE_END;
        for (int i = 0; i < 2; i++) {
            qemu_input_queue_mtt(NULL, phase, i, i + 1);
            qemu_input_queue_mtt_abs(NULL, INPUT_AXIS_X, i ? c : a, 0, 239, i, i + 1);
            qemu_input_queue_mtt_abs(NULL, INPUT_AXIS_Y, i ? d : b, 0, 431, i, i + 1);
        }
        qemu_input_event_sync();
    } else if (!strcmp(op, "key") && a < NANO7_BTN_COUNT) {
        nano7_pmu_button(a, b != 0);
    } else if (!strcmp(op, "battery")) {
        if (!nano7_pmu_replay_battery(a)) {
            fail_replay("invalid battery voltage");
            return;
        }
    } else if (!strcmp(op, "trace")) {
        if (!save_ring(a)) {
            fail_replay("no resident trace");
            return;
        }
    } else if (!strcmp(op, "frame")) {
        g_autofree char *file = g_strdup_printf("frame-%u.bgrx", a);
        const uint32_t *frame = nano7_ui_panel();
        static const uint32_t black[240 * 432];
        if (!g_file_set_contents(file, (const char *)(frame ? frame : black),
                                 sizeof(black), NULL)) {
            fail_replay("frame write failed");
            return;
        }
    } else if (!strcmp(op, "finish")) {
        fclose(plan);
        qemu_system_shutdown_request(SHUTDOWN_CAUSE_HOST_QMP_QUIT);
        return;
    } else {
        fail_replay("unknown operation");
        return;
    }
    arm_next();
}

void nano7_replay_init(void)
{
    const char *file = getenv("NANO7_REPLAY");
    if (!file) {
        return;
    }
    plan = fopen(file, "r");
    if (!plan) {
        error_report("cannot open Nano7 replay schedule");
        exit(EXIT_FAILURE);
    }
    timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, dispatch, NULL);
    nano7_clock_track(timer, true);
    arm_next();
}
