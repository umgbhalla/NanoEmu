/*
 * nano7_i2s.c -- I2S controller 0 (0x3ca00000, audio out) of the iPod nano
 * 7G (S5L8747) with a PCM sink on the host.
 *
 * RE (Session 27, snap6; docs/research/audio-path.md):
 *   +0x00 ctrl     enable writes 1; shutdown 0x080bdf38 writes 0 and spins
 *                  until bit 1 is SET -> bit 1 always reads 1
 *   +0x04 format   (old & 0x780) | 0x0b000019 (+0x40 for 24-bit words);
 *                  start ORs 0x80          +0x30 = 0x1000 (stored)
 *   +0x08 TX ctrl  start |= 6, stop &= ~4
 *   +0x10 TX FIFO  fed by DMA engine 1 (request line 10): s16 halfwords,
 *                  L/R interleaved
 *   +0x3c status   W1C; bit15 TX underrun, bit16 RX overrun (SFX drain latches TX)
 *   +0x40 divisor  272 (0x110) = 44.1 kHz, 250 (0xfa) = 48 kHz, ... ~12 MHz /
 *                  divisor; start writes 0x96 first, the rate routine then
 *                  writes the real divisor
 * No IRQ; the DMA engine paces playback, so the divisor sets the DMA rate
 * (nano7_dma_set_fifo_rate, 4 bytes per frame).
 *
 * Sink (audio-out=FILE / run.sh --audio-out): every byte written to the TX
 * FIFO is appended: raw s16le stereo, a WAV header when the name ends in
 * ".wav" (sizes patched at exit), non-blocking for a FIFO (dropped when no
 * reader keeps up). The exit summary gives seconds and peak level, to tell
 * real music from silence.
 *
 * Host audio (audiodev=ID, run.sh --audiodev, the macOS app): the same
 * stream also goes to a QEMU -audiodev (CoreAudio on macOS) through a ring
 * buffer. The guest's DMA paces the producer at the I2S rate and the host
 * device the consumer; whatever the ring holds beyond I2S_LAT_MAX_MS is
 * dropped (oldest first), so latency stays bounded if the two clocks
 * drift or the guest is fast-forwarded, and an empty ring plays silence
 * (pause, no music).
 *
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
#include "qemu/osdep.h"
#include "nano7_i2s.h"
#include "nano7_dma.h"
#include "nano7_clock.h"
#include "exec/address-spaces.h"
#include "qemu/error-report.h"
#include "migration/vmstate.h"
#include "audio/audio.h"
#include "qemu/timer.h"
#include "qapi/error.h"

#define I2S_SIZE        0x1000
#define I2S_TX_FIFO     0x10
#define I2S_BUF         65536
#define I2S_RING        (512 * 1024)    /* 2.9 s at 44.1 kHz */
#define I2S_LAT_MAX_MS  250
#define I2S_LAT_KEEP_MS 80              /* what is left after a trim */
#define I2S_PRIME_MS    60              /* the DMA writes 4 KB (23 ms) bursts:
                                         * buffer more before playing */
#define I2S_STOP_MS     250             /* dry this long = stopped */

typedef struct Nano7I2sState {
    MemoryRegion mr;
    hwaddr base;
    uint32_t regs[I2S_SIZE / 4];
    uint32_t rate;              /* frames / s */
    int fd;
    bool wav, fifo;
    uint8_t buf[I2S_BUF];
    unsigned buf_len;
    uint64_t bytes, dropped;
    int peak;
    /* host audio */
    QEMUSoundCard card;
    SWVoiceOut *voice;
    bool voice_active;
    bool muted;                 /* host audio muted (menu) */
    uint8_t *ring;
    unsigned ring_rd, ring_fill;
    bool primed;                /* enough buffered: draining */
    int64_t dry_since;          /* realtime ms the ring ran empty, or 0 */
    uint64_t trimmed, underruns;
} Nano7I2sState;

static Nano7I2sState *i2s_singleton;

static uint32_t i2s_rate_for(uint32_t div)
{
    static const uint32_t rates[] = { 8000, 11025, 12000, 16000, 22050, 24000,
                                      32000, 44100, 48000 };
    uint32_t r = div ? 12000000 / div : 44100, best = 44100, i;

    for (i = 0; i < ARRAY_SIZE(rates); i++) {   /* snap to a standard rate */
        if (abs((int)rates[i] - (int)r) < abs((int)best - (int)r)) {
            best = rates[i];
        }
    }
    return best;
}

static void i2s_wav_header(Nano7I2sState *s)
{
    uint8_t h[44];
    uint32_t data = s->bytes > 0xffffffd3u ? 0xffffffd3u : s->bytes;

    memcpy(h, "RIFF", 4);
    stl_le_p(h + 4, data + 36);
    memcpy(h + 8, "WAVEfmt ", 8);
    stl_le_p(h + 16, 16);
    stw_le_p(h + 20, 1);                /* PCM */
    stw_le_p(h + 22, 2);                /* stereo */
    stl_le_p(h + 24, s->rate);
    stl_le_p(h + 28, s->rate * 4);
    stw_le_p(h + 32, 4);
    stw_le_p(h + 34, 16);
    memcpy(h + 36, "data", 4);
    stl_le_p(h + 40, data);
    if (pwrite(s->fd, h, sizeof(h), 0) != sizeof(h)) {
        fprintf(stderr, "[nano7-i2s] WAV header write failed\n");
    }
}

static void i2s_flush(Nano7I2sState *s)
{
    ssize_t n;

    if (s->fd < 0 || !s->buf_len) {
        s->buf_len = 0;
        return;
    }
    n = write(s->fd, s->buf, s->buf_len);
    if (n < (ssize_t)s->buf_len) {
        s->dropped += s->buf_len - MAX(n, 0);
    }
    s->buf_len = 0;
}

/* ------------------------------------------------------- host audio --- */
static void i2s_ring_put(Nano7I2sState *s, uint8_t b)
{
    unsigned max = (uint64_t)s->rate * 4 * I2S_LAT_MAX_MS / 1000;

    if (s->ring_fill >= max) {          /* too far ahead: drop the oldest */
        unsigned keep = (uint64_t)s->rate * 4 * I2S_LAT_KEEP_MS / 1000 & ~3u;
        unsigned drop = s->ring_fill - keep;

        s->ring_rd = (s->ring_rd + drop) % I2S_RING;
        s->ring_fill = keep;
        s->trimmed += drop;
    }
    s->ring[(s->ring_rd + s->ring_fill) % I2S_RING] = b;
    s->ring_fill++;
}

/* the host device wants up to `avail` bytes */
static void i2s_audio_cb(void *opaque, int avail)
{
    Nano7I2sState *s = opaque;
    int64_t now = qemu_clock_get_ms(QEMU_CLOCK_REALTIME);

    /* nothing new since I2S_STOP_MS = the music stopped: prime again so the
     * next start does not stutter (an empty ring after a callback is
     * normal: QEMU's mixer buffers what it was given) */
    if (s->ring_fill >= 4) {
        s->dry_since = 0;
    } else if (!s->dry_since) {
        s->dry_since = now;
    } else if (s->primed && now - s->dry_since > I2S_STOP_MS) {
        s->primed = false;
        s->underruns++;
        AUD_set_active_out(s->voice, false);
        s->voice_active = false;
        return;
    }
    if (!s->primed) {
        if (s->ring_fill < (uint64_t)s->rate * 4 * I2S_PRIME_MS / 1000) {
            return;                     /* silence until primed */
        }
        s->primed = true;
    }
    while (avail > 0 && s->ring_fill >= 4) {
        unsigned n = MIN(MIN((unsigned)avail, s->ring_fill & ~3u),
                         I2S_RING - s->ring_rd);
        size_t done = AUD_write(s->voice, s->ring + s->ring_rd, n);

        if (!done) {
            break;
        }
        s->ring_rd = (s->ring_rd + done) % I2S_RING;
        s->ring_fill -= done;
        avail -= done;
    }
}

static void i2s_open_voice(Nano7I2sState *s)
{
    struct audsettings as = {
        .freq = s->rate, .nchannels = 2, .fmt = AUDIO_FORMAT_S16,
        .endianness = 0,
    };

    if (s->voice_active) {
        AUD_set_active_out(s->voice, false);
        s->voice_active = false;
    }
    s->voice = AUD_open_out(&s->card, s->voice, "nano7.i2s0", s, i2s_audio_cb,
                            &as);
    if (s->voice) {
        AUD_set_volume_out(s->voice, s->muted, 255, 255);
    }
    s->ring_rd = s->ring_fill = 0;
    s->primed = false;
    s->dry_since = 0;
}

void nano7_i2s_set_mute(bool mute)
{
    Nano7I2sState *s = i2s_singleton;

    if (!s) {
        return;
    }
    s->muted = mute;
    if (s->voice) {
        AUD_set_volume_out(s->voice, mute, 255, 255);
    }
    fprintf(stderr, "[nano7-i2s] host audio %s\n", mute ? "muted" : "on");
}

bool nano7_i2s_muted(void)
{
    return i2s_singleton && i2s_singleton->muted;
}

/* Assisted 39A10023 only. The captured mixer never requests DMA for the
 * ReadAlong voice. Consume the live buffers at the mixer clock instead.
 * boot.cjs reserves the voice inside the replaced disk read routine. */
#define SFX_VOICE 0x085504e0
#define SFX_RATE 44100

static struct {
    QEMUTimer *timer;
    FILE *events;
    int64_t origin;
    uint64_t frame;
    uint32_t desc, pcm, frames, repeat, cursor, volume;
    bool started, accepted, padding, mono;
} fx;

static bool sfx_ram(uint32_t p, uint32_t len)
{
    return !(p & 3) && p >= 0x08900000 && p < 0x0c000000 &&
           len <= 0x0c000000 - p;
}

static void sfx_event(const char *event, uint64_t count)
{
    if (fx.events) {
        fprintf(fx.events, "%" PRId64 ",%" PRIu64 ",%s,0x%08x,%" PRIu64 "\n",
                fx.origin + (int64_t)muldiv64(fx.frame, 1000000000, SFX_RATE),
                fx.frame, event, fx.desc, count);
        fflush(fx.events);
    }
}

static bool sfx_valid(uint32_t d)
{
    if (!sfx_ram(d, 0x68)) {
        return false;
    }
    uint32_t bytes = ldl_le_phys(&address_space_memory, d + 12);
    uint32_t rate = ldl_le_phys(&address_space_memory, d + 0x14);
    uint32_t channels = ldl_le_phys(&address_space_memory, d + 0x18);
    return bytes && bytes <= 1024 * 1024 &&
        ((channels == 2 && !(bytes & 3) && (rate == 22050 || rate == SFX_RATE)) ||
         (channels == 1 && !(bytes & 1) && rate == SFX_RATE)) &&
        sfx_ram(ldl_le_phys(&address_space_memory, d + 4), bytes) &&
        !ldub_phys(&address_space_memory, d + 0x10) &&
        ldl_le_phys(&address_space_memory, d + 0x1c) == 16 &&
        !ldl_le_phys(&address_space_memory, d + 0x38) &&
        !ldl_le_phys(&address_space_memory, d + 0x3c) &&
        ldub_phys(&address_space_memory, d + 0x51) == 1;
}

static void sfx_take(uint32_t d)
{
    AddressSpace *as = &address_space_memory;
    uint32_t rate = ldl_le_phys(as, d + 0x14);
    uint32_t ms = ldl_le_phys(as, d + 0x34);

    fx.desc = d;
    fx.pcm = ldl_le_phys(as, d + 4);
    fx.mono = ldl_le_phys(as, d + 0x18) == 1;
    fx.frames = ldl_le_phys(as, d + 12) / (fx.mono ? 2 : 4);
    fx.repeat = SFX_RATE / rate;
    fx.volume = MIN(ldl_le_phys(as, d + 0x24), 0x7fffu);
    fx.padding = false;
    fx.cursor = 0;
    stl_le_phys(as, SFX_VOICE, rate);
    stl_le_phys(as, SFX_VOICE + 0x0c, SFX_RATE);
    stl_le_phys(as, SFX_VOICE + 0x48, (uint64_t)ms * SFX_RATE / 1000);
    stl_le_phys(as, SFX_VOICE + 0x50, fx.frames);
    stl_le_phys(as, SFX_VOICE + 0x78, d);
    stl_le_phys(as, d + 0x40, fx.frames);
    stl_le_phys(as, d + 0x48, SFX_VOICE);
    stb_phys(as, d + 0x64, 1);
    sfx_event("take", fx.frames * fx.repeat);
}

static void sfx_release(void)
{
    stl_le_phys(&address_space_memory, fx.desc + 0x48, 0);
    stb_phys(&address_space_memory, fx.desc + 0x64, 0);
    stl_le_phys(&address_space_memory, SFX_VOICE + 0x78, 0);
    fx.desc = 0;
}

static void i2s_write(void *opaque, hwaddr off, uint64_t v, unsigned size);

static void sfx_emit(Nano7I2sState *s, uint32_t pair)
{
    i2s_write(s, I2S_TX_FIFO, (int16_t)pair * (int)fx.volume / 32767, 2);
    i2s_write(s, I2S_TX_FIFO, (int16_t)(pair >> 16) * (int)fx.volume / 32767, 2);
    fx.frame++;
}

static void sfx_tick(void *opaque)
{
    Nano7I2sState *s = opaque;
    AddressSpace *as = &address_space_memory;
    uint64_t end = muldiv64(nano7_now_ns() - fx.origin, SFX_RATE, 1000000000);

    while (fx.desc && fx.frame < end) {
        uint32_t total = fx.frames * fx.repeat;
        while (fx.frame < end && fx.cursor < total) {
            if (fx.mono) {
                uint32_t sample = lduw_le_phys(as, fx.pcm + 2 * fx.cursor);
                sfx_emit(s, sample * 0x10001u);
            } else {
                sfx_emit(s, ldl_le_phys(as, fx.pcm + 4 * (fx.cursor / fx.repeat)));
            }
            fx.cursor++;
        }
        stl_le_phys(as, SFX_VOICE + 0x50, fx.frames - fx.cursor / fx.repeat);
        if (fx.cursor < total) {
            break;
        }
        /* 0x0863149c consumes the render budget. Only the unused output
         * frames reach 0x08631554, where +48 counts down after +50. */
        uint32_t pad = ldl_le_phys(as, SFX_VOICE + 0x48);
        if (pad) {
            if (!fx.padding) {
                sfx_event("padding", pad);
                fx.padding = true;
            }
            while (pad && fx.frame < end) {
                sfx_emit(s, 0);
                pad--;
            }
            stl_le_phys(as, SFX_VOICE + 0x48, pad);
            if (pad) {
                break;
            }
        }
        uint32_t next = ldl_le_phys(as, fx.desc + 0x54);
        sfx_event("complete", 0);
        sfx_release();
        if (sfx_valid(next)) {
            sfx_take(next);
        } else {
            sfx_event(next ? "invalid" : "empty", next);
            s->regs[0x3c / 4] |= 1u << 15;
        }
    }
    if (fx.desc) {
        nano7_timer_mod(fx.timer, nano7_now_ns() + 1000000);
    }
}

static void sfx_play(Nano7I2sState *s, uint32_t d)
{
    fx.accepted = sfx_valid(d);
    if (!fx.accepted) {
        return;
    }
    int64_t now = nano7_now_ns();
    if (!fx.started) {
        fx.started = true;
        fx.origin = now;
    }
    sfx_tick(s);
    if (fx.desc) {
        sfx_event("replace", 0);
        sfx_release();
    }
    uint64_t end = muldiv64(now - fx.origin, SFX_RATE, 1000000000);
    if (end > fx.frame) {
        sfx_event("gap", end - fx.frame);
        while (fx.frame < end) {
            sfx_emit(s, 0);
        }
    }
    sfx_take(d);
    nano7_timer_mod(fx.timer, nano7_now_ns() + 1000000);
}

static void i2s_summary(void)
{
    Nano7I2sState *s = i2s_singleton;

    if (!s) {
        return;
    }
    i2s_flush(s);
    if (fx.events) {
        sfx_event("exit", s->dropped);
        fclose(fx.events);
    }
    if (s->fd >= 0 && s->wav) {
        i2s_wav_header(s);
    }
    fprintf(stderr, "[nano7-i2s] summary: %" PRIu64 " bytes = %.1f s of "
            "%u Hz s16 stereo, peak %d / 32767%s, %" PRIu64 " dropped\n",
            s->bytes, s->rate ? s->bytes / 4.0 / s->rate : 0, s->rate,
            s->peak, s->peak ? "" : " (silence)", s->dropped);
    if (s->voice) {
        fprintf(stderr, "[nano7-i2s] host audio: %" PRIu64 " bytes trimmed "
                "(latency cap), %" PRIu64 " stops\n", s->trimmed,
                s->underruns);
    }
}

static void i2s_set_rate(Nano7I2sState *s)
{
    uint32_t r = i2s_rate_for(s->regs[0x40 / 4]);

    if (r != s->rate) {
        s->rate = r;
        fprintf(stderr, "[nano7-i2s] sample rate %u Hz (divisor %u)\n", r,
                s->regs[0x40 / 4]);
        if (s->fd >= 0 && s->wav) {
            i2s_wav_header(s);
        }
        if (s->voice) {
            i2s_open_voice(s);
        }
    }
    nano7_dma_set_fifo_rate(s->base + I2S_TX_FIFO, s->rate * 4);
}

static uint64_t i2s_read(void *opaque, hwaddr off, unsigned size)
{
    Nano7I2sState *s = opaque;

    switch (off & ~3) {
    case 0x00:
        return s->regs[0] | 2;          /* idle / reset done */
    case 0x3c:
        return s->regs[0x3c / 4];
    case 0xff0:
        return fx.timer ? fx.accepted : s->regs[0xff0 / 4];
    case I2S_TX_FIFO:
        return 0;
    default:
        return s->regs[off / 4];
    }
}

static void i2s_write(void *opaque, hwaddr off, uint64_t v, unsigned size)
{
    Nano7I2sState *s = opaque;
    unsigned i;

    if ((off & ~3) == I2S_TX_FIFO) {
        for (i = 0; i < size; i++) {
            if (s->voice) {
                i2s_ring_put(s, v >> (8 * i));
            }
            if (s->fd < 0) {
                continue;
            }
            s->buf[s->buf_len++] = v >> (8 * i);
            if (s->buf_len == I2S_BUF) {
                i2s_flush(s);
            }
        }
        /* An active empty voice starts QEMU's virtual audio timer before
         * assisted RetailOS can boot. Start only once PCM is queued. */
        if (s->voice && !s->voice_active &&
            s->ring_fill >= (uint64_t)s->rate * 4 * I2S_PRIME_MS / 1000) {
            s->voice_active = true;
            AUD_set_active_out(s->voice, true);
        }
        if (size == 2) {                /* track the level of real audio */
            int smp = abs((int16_t)v);

            s->peak = MAX(s->peak, smp);
        }
        s->bytes += size;
        return;
    }
    if (off == 0x3c) {
        s->regs[off / 4] &= ~v;
        return;
    }
    if (off == 0xff0 && fx.timer) {
        sfx_play(s, v);
        return;
    }
    s->regs[off / 4] = v;
    if (off == 0x40) {
        i2s_set_rate(s);
    }
}

static const MemoryRegionOps i2s_ops = {
    .read = i2s_read,
    .write = i2s_write,
    .endianness = DEVICE_NATIVE_ENDIAN,
    .valid = { .min_access_size = 1, .max_access_size = 4 },
    .impl = { .min_access_size = 1, .max_access_size = 4 },
};

static int i2s_post_load(void *opaque, int version_id)
{
    i2s_set_rate(opaque);
    return 0;
}

static const VMStateDescription vmstate_i2s = {
    .name = "nano7-i2s",
    .version_id = 1,
    .minimum_version_id = 1,
    .post_load = i2s_post_load,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT32_ARRAY(regs, Nano7I2sState, I2S_SIZE / 4),
        VMSTATE_END_OF_LIST()
    }
};

void nano7_i2s_attach(MemoryRegion *parent, hwaddr base,
                      const char *audio_out, const char *audiodev)
{
    Nano7I2sState *s = g_new0(Nano7I2sState, 1);
    struct stat st;

    s->base = base;
    s->fd = -1;
    s->rate = 44100;
    if (audio_out) {
        s->fifo = stat(audio_out, &st) == 0 && S_ISFIFO(st.st_mode);
        /* O_RDWR on a FIFO never blocks waiting for a reader */
        s->fd = open(audio_out, s->fifo ? O_RDWR | O_NONBLOCK :
                     O_WRONLY | O_CREAT | O_TRUNC, 0644);
        if (s->fd < 0) {
            fprintf(stderr, "[nano7-i2s] audio-out %s: %s\n", audio_out,
                    strerror(errno));
            exit(1);
        }
        s->wav = !s->fifo && g_str_has_suffix(audio_out, ".wav");
        if (s->wav) {
            i2s_wav_header(s);
            lseek(s->fd, 44, SEEK_SET);
        }
        fprintf(stderr, "[nano7-i2s] audio-out %s (%s)\n", audio_out,
                s->fifo ? "FIFO, raw s16le stereo" : s->wav ? "WAV" :
                "raw s16le stereo");
    }
    if (audiodev) {
        Error *err = NULL;

        s->card.state = audio_state_by_name(audiodev, &err);
        if (!s->card.state || !AUD_register_card("nano7.i2s", &s->card,
                                                 &err)) {
            error_reportf_err(err, "nano7: audiodev %s: ", audiodev);
            exit(1);
        }
        s->ring = g_malloc(I2S_RING);
        i2s_open_voice(s);
        fprintf(stderr, "[nano7-i2s] host audio via audiodev '%s'%s\n",
                audiodev, s->voice ? "" : ": cannot open a voice");
    }
    if (g_strcmp0(getenv("NANO7_SFX"), "1") == 0) {
        fx.timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, sfx_tick, s);
        nano7_clock_track(fx.timer, true);
        if (s->wav) {
            g_autofree char *path = g_strconcat(audio_out, ".csv", NULL);
            fx.events = fopen(path, "w");
            if (!fx.events) {
                error_report("cannot create SFX timestamps: %s", path);
                exit(1);
            }
            fprintf(fx.events, "guest_ns,frame,event,descriptor,frames\n");
        }
    }
    i2s_singleton = s;
    atexit(i2s_summary);
    nano7_dma_set_fifo_rate(base + I2S_TX_FIFO, s->rate * 4);
    vmstate_register_any(NULL, &vmstate_i2s, s);
    memory_region_init_io(&s->mr, NULL, &i2s_ops, s, "nano7.i2s0", I2S_SIZE);
    memory_region_add_subregion_overlap(parent, base, &s->mr, 0);
}
