/*
 * nano7_touch.c -- the iPod nano 7G multitouch controller as RetailOS sees
 * it: serial port 2 at 0x3d200000 (VIC IRQ 11) plus the report-ready line
 * GPIO 0x26 (group 1 bit 30, VIC IRQ 32). The host mouse drives it: press,
 * drag and release become touch reports (one contact).
 *
 * Driver (Session 21 RE, snap6; docs/research/touch-input.md): the ready
 * callback 0x08163ab1 masks GPIO 0x26 and wakes MultitouchTask (event
 * 0x43), which runs 0x0816b5d8: a 16-byte length query, then a fetch of
 * L + 5 bytes, then re-arms the line (0x083f6f3c(0x26, 1): mask bit set,
 * pending cleared). Each transfer is full duplex through 0x083f4ee8:
 *   +0x00 control   bits 2/3 = flush both FIFOs (driver spins on levels)
 *   +0x04 xfer ctl  read back; bit8 = START (cleared by the handler)
 *   +0x08 status    bit0 / bit22 done, bit1 TX wants data, bit5 RX has
 *                   data (W1C); bits 10:6 TX level, 15:11 RX level (live)
 *   +0x0c CS        bit1 clear = selected     +0x10 TX (word, low byte)
 *   +0x20 RX pop    +0x34 / +0x4c lengths (written, = transfer size)
 * Handler 0x08000fec: drains RX while the level is nonzero, fills TX on
 * bit1, signals event 0x44 on bit0/bit22, writes the status back.
 * Replies (by tx[2]): query (0) -> 16 bytes, LE16 L at 1, LE16 sum of
 * bytes 0..13 at 14 (L = 0: nothing to report); fetch (1) -> EA, 01, LE16
 * L, header checksum (bytes 0..4 sum to 0), payload (L - 2 bytes), LE16
 * payload sum. Payload: [0] 0x44, [2] record offset, [0x10] count, [0x11]
 * stride; record: id, state (3 down, 4 move, >= 5 up), type (1), 0, s16 X,
 * s16 Y raw. Pixels: x = (rawX + 75) * 239 / 2845, y = 431 - (rawY + 75) *
 * 431 / 5250 (inverted here). Down / move / up are separate reports, each
 * announced by a falling edge on GPIO 0x26 once the OS has re-armed it.
 *
 * Loader protocol (Session 66; after a sleep / wake the OS restarts the
 * chip and uploads its firmware: 0x0801937c -> 0x0801f9dc -> probe
 * 0x08024988, upload 0x0802579c; failing 3 times panics at 0x08012b64 and
 * reboots - the wake crash). Frames are keyed by their first two bytes
 * (report frames start ea 01):
 *   19 c1 + 18 e1 x7   reset / enter loader            (status = 4bc1)
 *   1a a1 ...          status read: every 2 RX bytes = status, big endian;
 *                      the probe accepts 4bc1 (and a few other codes)
 *   18 e1 + data       firmware chunk, up to 0x1ff0 + 0x10 bytes, TX only
 *                                                      (status = 4bc1)
 *   1e 33 + 12 bytes   chip register write             (status = 4ad1)
 *   1f 01, 1d 53 ...   start the firmware / final setup (nothing checked)
 * The driver checks no checksum, only the status codes.
 * Model: transfers complete ~20 us after the last TX byte; the ready line
 * goes low while a report is queued and the line is armed, and back high
 * when the chip select is released after the transfer that served it.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
#include "qemu/osdep.h"
#include "nano7_touch.h"
#include "nano7_gpio.h"
#include "qemu/timer.h"
#include "ui/input.h"
#include "nano7_ui.h"
#include "migration/vmstate.h"
#include "nano7_clock.h"

#define TP_SIZE         0x1000
#define TP_MAX_XFER     0x200
#define TP_QUEUE        32
#define TP_XFER_NS      20000
#define TP_POLL_NS      2000000         /* ready-line re-assert check */
#define TP_REC_OFF      0x12
#define TP_REC_STRIDE   0x10
#define TP_W            240
#define TP_H            432

#define ST_DONE         (1u << 0)
#define ST_TXREQ        (1u << 1)
#define ST_RXDATA       (1u << 5)
#define ST_DONE2        (1u << 22)

typedef struct TouchReport {
    uint8_t state;
    uint8_t id; /* occupies former alignment byte; zero means mouse */
    int16_t x, y;                       /* raw controller coordinates */
} TouchReport;

typedef struct Nano7TouchState {
    MemoryRegion mr;
    uint32_t regs[TP_SIZE / 4];
    uint32_t flags;                     /* latched status bits */
    bool trace;                         /* NANO7_TOUCH_TRACE: log transfers */
    uint16_t ld_status;                 /* loader status (firmware upload) */
    unsigned ld_frames;                 /* loader frames seen (log a few) */
    qemu_irq irq;
    QEMUTimer *xfer_timer, *poll_timer;
    uint8_t tx[TP_MAX_XFER], rx[TP_MAX_XFER];
    unsigned tx_len, tx_want, rx_len, rx_pos;
    bool busy, served;                  /* transfer active / took a report */
    bool line_low;
    TouchReport q[TP_QUEUE];
    unsigned q_head, q_n;
    int px, py;                         /* pointer position, display px */
    int64_t abs_u, abs_v;               /* raw absolute pointer position */
    int last_px, last_py;               /* position of the last report */
    bool down;
    bool moved;
    bool button_pending, button_down;
    /* QMP mtt supplies a complete pair in one input-send-event. */
    TouchReport pair[2];
    int mx[2], my[2];
    unsigned pending;
    uint64_t reports, fetches;
} Nano7TouchState;

static void tp_update(Nano7TouchState *s)
{
    qemu_set_irq(s->irq, (s->flags & (ST_DONE | ST_TXREQ | ST_RXDATA |
                                      ST_DONE2)) != 0);
}

static uint32_t tp_status(Nano7TouchState *s)
{
    unsigned rx_level = MIN(s->rx_len - s->rx_pos, 31u);

    return s->flags | rx_level << 11;   /* TX level always 0 */
}

/* drive the ready line low when a report waits and the OS listens */
static void tp_poll(void *opaque)
{
    Nano7TouchState *s = opaque;

    if (s->q_n && !s->line_low && !s->busy &&
        nano7_gpio_irq_armed(NANO7_GPIO_TOUCH)) {
        s->line_low = true;
        nano7_gpio_set_level(NANO7_GPIO_TOUCH, 0);
    }
    if (s->q_n) {
        timer_mod_ns(s->poll_timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) +
                     TP_POLL_NS);
    }
}

static void tp_fill(TouchReport *r, uint8_t state, int px, int py)
{
    r->state = state;
    r->id = 0;
    /* invert x = (rawX + 75) * 239 / 2845,
     *        y = 431 - (rawY + 75) * 431 / 5250 */
    r->x = (px * 2845 + 238) / 239 - 75;
    r->y = ((TP_H - 1 - py) * 5250 + 430) / 431 - 75;
}

static void tp_queue(Nano7TouchState *s, uint8_t state, int px, int py)
{
    TouchReport *r;

    px = MAX(0, MIN(px, TP_W - 1));
    py = MAX(0, MIN(py, TP_H - 1));
    if (state == 4 && s->q_n) {         /* coalesce queued moves */
        TouchReport *last = &s->q[(s->q_head + s->q_n - 1) % TP_QUEUE];

        if (last->state == 4 && !last->id) {
            r = last;
            goto fill;
        }
    }
    if (s->q_n == TP_QUEUE) {
        return;
    }
    r = &s->q[(s->q_head + s->q_n++) % TP_QUEUE];
fill:
    tp_fill(r, state, px, py);
    /* Keep the endpoints for crash diagnosis. Avoid logging every move
     * once the initial touch path has been exercised. */
    if (s->reports++ < 64 || state != 4) {
        fprintf(stderr, "[nano7-touch] t=%.3f s %s at (%d, %d) raw (%d, %d)\n",
                qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) / 1e9,
                state == 3 ? "down" : state == 4 ? "move" : "up", px, py,
                r->x, r->y);
    }
    tp_poll(s);
}

static void tp_put16(uint8_t *p, unsigned v)
{
    p[0] = v;
    p[1] = v >> 8;
}

/* all TX bytes are in: build the full-duplex reply */
static void tp_reply(Nano7TouchState *s)
{
    unsigned n = MIN(s->tx_want, TP_MAX_XFER), i, sum = 0;
    uint8_t *r = s->rx;
    uint16_t cmd = n >= 2 ? s->tx[0] << 8 | s->tx[1] : 0;

    unsigned contacts = s->q_n >= 2 && s->q[s->q_head].id == 1 &&
        s->q[(s->q_head + 1) % TP_QUEUE].id == 2 ? 2 : 1;
    unsigned payload = TP_REC_OFF + TP_REC_STRIDE * contacts;

    memset(r, 0, n);
    s->served = false;
    if (cmd != 0xea01) {                /* loader protocol (see the top) */
        switch (cmd) {
        case 0x1aa1:                    /* status read */
            for (i = 0; i + 1 < n; i += 2) {
                r[i] = s->ld_status >> 8;
                r[i + 1] = s->ld_status;
            }
            break;
        case 0x19c1:                    /* reset */
        case 0x18e1:                    /* firmware chunk */
            s->ld_status = 0x4bc1;
            break;
        case 0x1e33:                    /* register write */
            s->ld_status = 0x4ad1;
            break;
        default:
            break;
        }
        if (s->ld_frames++ < 4 || cmd == 0x1f01) {
            fprintf(stderr, "[nano7-touch] t=%.3f s loader frame %04x, %u "
                    "bytes (status %04x)\n", nano7_now_ns() / 1e9, cmd,
                    s->tx_want, s->ld_status);
        }
    } else if (n >= 3 && s->tx[2] == 0 && n >= 16) {    /* length query */
        r[0] = 0xea;
        tp_put16(r + 1, s->q_n ? payload + 2 : 0);
        for (i = 0; i < 14; i++) {
            sum += r[i];
        }
        tp_put16(r + 14, sum);
    } else if (n >= 3 && s->tx[2] == 1 && s->q_n &&
               n == payload + 2 + 5) {               /* fetch */
        TouchReport *rep = &s->q[s->q_head];
        uint8_t *p = r + 5;

        r[0] = 0xea;
        r[1] = 0x01;
        tp_put16(r + 2, payload + 2);
        r[4] = -(r[0] + r[1] + r[2] + r[3]);
        p[0] = 0x44;
        p[2] = TP_REC_OFF;
        if (contacts == 2 && getenv("NANO7_REPLAY")) {
            fprintf(stderr, "[nano7-touch] pair fetched state=%u\n", rep->state);
        }
        p[0x10] = contacts;
        p[0x11] = TP_REC_STRIDE;
        for (i = 0; i < contacts; i++) {
            uint8_t *record = p + TP_REC_OFF + i * TP_REC_STRIDE;

            rep = &s->q[(s->q_head + i) % TP_QUEUE];
            record[0] = rep->id ? rep->id : 1;
            record[1] = rep->state;
            record[2] = 1;
            tp_put16(record + 4, rep->x);
            tp_put16(record + 6, rep->y);
        }
        for (i = 0; i < payload; i++) {
            sum += p[i];
        }
        tp_put16(r + 5 + payload, sum);
        s->q_head = (s->q_head + contacts) % TP_QUEUE;
        s->q_n -= contacts;
        s->served = true;
        s->fetches++;
    }
    s->rx_len = n;
    s->rx_pos = 0;
    if (s->trace) {                     /* NANO7_TOUCH_TRACE=1 */
        fprintf(stderr, "[nano7-touch] t=%.3f s xfer %u: tx",
                nano7_now_ns() / 1e9, n);
        for (i = 0; i < MIN(n, 24u); i++) {
            fprintf(stderr, " %02x", s->tx[i]);
        }
        fprintf(stderr, "%s / rx", n > 24 ? " ..." : "");
        for (i = 0; i < MIN(n, 8u); i++) {
            fprintf(stderr, " %02x", r[i]);
        }
        fprintf(stderr, "\n");
    }
}

static void tp_xfer_done(void *opaque)
{
    Nano7TouchState *s = opaque;

    tp_reply(s);
    s->busy = false;
    s->flags |= ST_DONE | ST_DONE2 | ST_RXDATA;
    tp_update(s);
}

static uint64_t tp_read(void *opaque, hwaddr off, unsigned size)
{
    Nano7TouchState *s = opaque;

    switch (off) {
    case 0x08:
        return tp_status(s);
    case 0x20:
        return s->rx_pos < s->rx_len ? s->rx[s->rx_pos++] : 0;
    default:
        return s->regs[off / 4];
    }
}

static void tp_write(void *opaque, hwaddr off, uint64_t value, unsigned size)
{
    Nano7TouchState *s = opaque;
    uint32_t v = value, old = s->regs[off / 4];

    switch (off) {
    case 0x00:
        if (v & 0xc) {                  /* flush FIFOs */
            s->rx_len = s->rx_pos = 0;
        }
        break;
    case 0x04:
        if ((v & 0x100) && !(old & 0x100) && !s->busy) {    /* START */
            /* firmware chunks are ~8 KB: count every byte, keep the
             * first TP_MAX_XFER (all a reply needs) */
            s->tx_want = MIN(MAX(s->regs[0x4c / 4], s->regs[0x34 / 4]),
                             0x10000);
            s->tx_len = 0;
            s->busy = true;
            s->flags |= ST_TXREQ;
        }
        break;
    case 0x08:
        s->flags &= ~v;
        break;
    case 0x0c:
        if ((v & 2) && !(old & 2) && s->line_low && s->served) {
            s->line_low = false;        /* report delivered: line idle */
            nano7_gpio_set_level(NANO7_GPIO_TOUCH, 1);
            s->served = false;
            tp_poll(s);
        }
        break;
    case 0x10:
        if (s->busy && s->tx_len < s->tx_want) {
            if (s->tx_len < TP_MAX_XFER) {
                s->tx[s->tx_len] = v;
            }
            s->tx_len++;
            if (s->tx_len == s->tx_want) {
                s->flags &= ~ST_TXREQ;
                timer_mod_ns(s->xfer_timer,
                             qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) +
                             TP_XFER_NS);
            }
        }
        break;
    }
    s->regs[off / 4] = v;
    tp_update(s);
}

static const MemoryRegionOps tp_ops = {
    .read = tp_read,
    .write = tp_write,
    .endianness = DEVICE_NATIVE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

static void tp_pointer_button(Nano7TouchState *s, bool down)
{
    /* The front end can capture a press and its release for a drawn button. */
    if (!s->down && nano7_ui_pointer_button(down)) {
        return;
    }
    if (down != s->down) {
        s->down = down;
        tp_queue(s, down ? 3 : 5, s->px, s->py);
        s->last_px = s->px;
        s->last_py = s->py;
        s->moved = false;
    }
}

/* host absolute mouse -> touch reports */
static void tp_input_event(DeviceState *dev, QemuConsole *src,
                           InputEvent *evt)
{
    Nano7TouchState *s = (Nano7TouchState *)dev;

    switch (evt->type) {
    case INPUT_EVENT_KIND_MTT: {
        InputMultiTouchEvent *m = evt->u.mtt.data;
        if (m->slot < 0 || m->slot > 1) {
            break;
        }
        int slot = m->slot;
        if (m->type == INPUT_MULTI_TOUCH_TYPE_DATA) {
            int pos = CLAMP(m->value, 0, INPUT_EVENT_ABS_MAX);
            if (m->axis == INPUT_AXIS_X) {
                s->mx[slot] = (pos * (TP_W - 1) + 16383) / 32767;
            } else if (m->axis == INPUT_AXIS_Y) {
                s->my[slot] = (pos * (TP_H - 1) + 16383) / 32767;
            }
        } else {
            s->pair[slot].state = m->type == INPUT_MULTI_TOUCH_TYPE_BEGIN ? 3 :
                m->type == INPUT_MULTI_TOUCH_TYPE_UPDATE ? 4 : 5;
            s->pending |= 1u << slot;
        }
        break;
    }
    case INPUT_EVENT_KIND_ABS: {
        InputMoveEvent *m = evt->u.abs.data;
        int64_t v = m->value - INPUT_EVENT_ABS_MIN;
        int64_t range = INPUT_EVENT_ABS_MAX - INPUT_EVENT_ABS_MIN + 1;

        if (m->axis == INPUT_AXIS_X) {
            s->abs_u = v;
        } else if (m->axis == INPUT_AXIS_Y) {
            s->abs_v = v;
        }
        /* the console may be rotated / zoomed (nano7_ui.c) */
        nano7_ui_map_touch(s->abs_u, s->abs_v, range, &s->px, &s->py);
        s->moved = true;
        break;
    }
    case INPUT_EVENT_KIND_BTN: {
        InputBtnEvent *b = evt->u.btn.data;

        if (b->button != INPUT_BUTTON_LEFT) {
            break;
        }
        if (s->button_pending) {
            tp_pointer_button(s, s->button_down);
        }
        /* Cocoa can send the edge before its absolute coordinates. */
        s->button_pending = true;
        s->button_down = b->down;
        break;
    }
    default:
        break;
    }
}

static void tp_input_sync(DeviceState *dev)
{
    Nano7TouchState *s = (Nano7TouchState *)dev;

    if (s->pending == 3 && s->q_n <= TP_QUEUE - 2) {
        for (int i = 0; i < 2; i++) {
            TouchReport *r = &s->q[(s->q_head + s->q_n++) % TP_QUEUE];
            tp_fill(r, s->pair[i].state, s->mx[i], s->my[i]);
            r->id = i + 1;
        }
        tp_poll(s);
    }
    s->pending = 0;
    if (s->button_pending) {
        s->button_pending = false;
        tp_pointer_button(s, s->button_down);
    }
    if (s->down && s->moved &&
        (s->px != s->last_px || s->py != s->last_py)) {
        tp_queue(s, 4, s->px, s->py);
        s->last_px = s->px;
        s->last_py = s->py;
    }
    s->moved = false;
}

static const QemuInputHandler tp_input_handler = {
    .name  = "nano7 touchscreen",
    .mask  = INPUT_EVENT_MASK_BTN | INPUT_EVENT_MASK_ABS | INPUT_EVENT_MASK_MTT,
    .event = tp_input_event,
    .sync  = tp_input_sync,
};

static int tp_post_load(void *opaque, int version_id)
{
    tp_update(opaque);
    return 0;
}

static bool tp_finger_needed(void *opaque)
{
    return true;
}

/* The guest saw a press with no release yet when the state was saved: the
 * host pointer is not part of the state, so release the finger where the
 * guest last saw it (else the touch sticks, and the host's next release is
 * dropped as a repeat). Delivered through the poll timer once every device
 * is loaded. */
static int tp_finger_post_load(void *opaque, int version_id)
{
    Nano7TouchState *s = opaque;

    if (s->down) {
        fprintf(stderr, "[nano7-touch] state load: finger was down at "
                "(%d, %d), releasing it\n", s->last_px, s->last_py);
        s->down = false;
        s->moved = false;
        if (s->q_n < TP_QUEUE) {
            tp_fill(&s->q[(s->q_head + s->q_n++) % TP_QUEUE], 5,
                    s->last_px, s->last_py);
        }
        timer_mod_ns(s->poll_timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) +
                     TP_POLL_NS);
    }
    return 0;
}

static const VMStateDescription vmstate_touch_finger = {
    .name = "nano7-touch/finger",
    .version_id = 1,
    .minimum_version_id = 1,
    .needed = tp_finger_needed,
    .post_load = tp_finger_post_load,
    .fields = (const VMStateField[]) {
        VMSTATE_BOOL(down, Nano7TouchState),
        VMSTATE_INT32(last_px, Nano7TouchState),
        VMSTATE_INT32(last_py, Nano7TouchState),
        VMSTATE_END_OF_LIST()
    }
};

static const VMStateDescription vmstate_touch = {
    .name = "nano7-touch",
    .version_id = 1,
    .minimum_version_id = 1,
    .post_load = tp_post_load,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT32_ARRAY(regs, Nano7TouchState, TP_SIZE / 4),
        VMSTATE_UINT32(flags, Nano7TouchState),
        VMSTATE_TIMER_PTR(xfer_timer, Nano7TouchState),
        VMSTATE_TIMER_PTR(poll_timer, Nano7TouchState),
        VMSTATE_UINT8_ARRAY(tx, Nano7TouchState, TP_MAX_XFER),
        VMSTATE_UINT8_ARRAY(rx, Nano7TouchState, TP_MAX_XFER),
        VMSTATE_UINT32(tx_len, Nano7TouchState),
        VMSTATE_UINT32(tx_want, Nano7TouchState),
        VMSTATE_UINT32(rx_len, Nano7TouchState),
        VMSTATE_UINT32(rx_pos, Nano7TouchState),
        VMSTATE_BOOL(busy, Nano7TouchState),
        VMSTATE_BOOL(served, Nano7TouchState),
        VMSTATE_BOOL(line_low, Nano7TouchState),
        VMSTATE_BUFFER_UNSAFE(q, Nano7TouchState, 1,
                              sizeof(TouchReport) * TP_QUEUE),
        VMSTATE_UINT32(q_head, Nano7TouchState),
        VMSTATE_UINT32(q_n, Nano7TouchState),
        VMSTATE_END_OF_LIST()
    },
    .subsections = (const VMStateDescription * const []) {
        &vmstate_touch_finger,
        NULL
    }
};

void nano7_touch_attach(MemoryRegion *parent, hwaddr base, qemu_irq irq)
{
    Nano7TouchState *s = g_new0(Nano7TouchState, 1);
    QemuInputHandlerState *hs;

    s->trace = getenv("NANO7_TOUCH_TRACE") != NULL;
    s->ld_status = 0x4bc1;
    s->irq = irq;
    s->xfer_timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, tp_xfer_done, s);
    s->poll_timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, tp_poll, s);
    nano7_clock_track(s->xfer_timer, false);
    nano7_clock_track(s->poll_timer, false);
    nano7_gpio_model_pin(NANO7_GPIO_TOUCH, 1);
    vmstate_register_any(NULL, &vmstate_touch, s);
    memory_region_init_io(&s->mr, NULL, &tp_ops, s, "nano7.touch", TP_SIZE);
    memory_region_add_subregion_overlap(parent, base, &s->mr, 0);
    /* the handler only uses dev as an opaque cookie */
    hs = qemu_input_handler_register((DeviceState *)s, &tp_input_handler);
    qemu_input_handler_activate(hs);
}
