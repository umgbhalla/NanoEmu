/* Reuse ReadAlong's S5 deterministic voice, FAT and decoder hooks.
 * Replace its total-free estimate with a bounded first-fit arena. */
#define main s5_main
#define hb_os_alloc s5_alloc
#define hb_os_free s5_free
#define hb_os_heap_largest s5_largest
#include "test_audio_host.c"
#undef main
#undef hb_os_alloc
#undef hb_os_free
#undef hb_os_heap_largest
#include "ra_chapter.h"
#include <stdalign.h>

#define REQUIRE(ok) do { if (!(ok)) { fprintf(stderr, "failed: %s at %d\n", #ok, __LINE__); exit(1); } } while (0)
static alignas(16) unsigned char arena[4 << 20];
static struct block { uint32_t start, size; } blocks[64];
static int used;

static uint32_t gap(int i, uint32_t *start)
{
    *start = i ? blocks[i-1].start + blocks[i-1].size : 0;
    return (i == used ? sizeof arena : blocks[i].start) - *start;
}

uint32_t hb_os_heap_largest(void)
{
    uint32_t best = 0, start;
    for (int i = 0; i <= used; ++i) {
        uint32_t n = gap(i, &start);
        if (n > best) best = n;
    }
    return best;
}

void *hb_os_alloc(uint32_t n)
{
    if (!n || n > sizeof arena || used == 64) return NULL;
    n = (n + 15) & ~15u;
    for (int i = 0; i <= used; ++i) {
        uint32_t start;
        if (gap(i, &start) < n) continue;
        memmove(blocks+i+1, blocks+i, (used-i)*sizeof *blocks);
        blocks[i] = (struct block){start, n};
        used++;
        return arena + start;
    }
    return NULL;
}

void hb_os_free(void *p)
{
    if (!p) return;
    int i = 0;
    while (i < used && arena + blocks[i].start != p) i++;
    REQUIRE(i < used);
    used--;
    memmove(blocks+i, blocks+i+1, (used-i)*sizeof *blocks);
}

static int read_text(const char *name, char *buf, int cap)
{
    int n = hb_fs_read(name, buf, cap);
    if (n >= cap) return -1;
    buf[n] = 0;
    return n;
}

/* The long run has no LVGL surface. ARM checks pagination separately. */
static int no_pages(ra_chapter_t *ch, const char *const *s, const uint8_t *para, int *out)
{
    return 0;
}

static chapter_meta_t chapters[128];
static chapter_view_t primary;
static chapter_load_t load;

int main(int argc, char **argv)
{
    int full = argc == 2 && !strcmp(argv[1], "--full");
    cfg_default();
    cfg.dec_full_us = 712;
    cfg.bytes_per_s = 16384000;
    cfg.open_us = 2500;
    cfg.call_us = 250;
    ra_stream_info_t in = {.present=1, .format="mp3-cbr-segments", .codec="mp3",
        .dir="audio/seg", .pattern="s%04d.mp3", .sample_rate=22050, .channels=1,
        .bitrate_kbps=48, .frame_samples=576, .frames_per_segment=1280, .preroll_frames=4};
    int count;
    REQUIRE(scanf("%d%d%d%d", &in.total_frames, &in.segment_count, &in.duration_ms, &count) == 4);
    REQUIRE(count >= 2 && count <= 128);
    for (int i = 0; i < count; ++i) {
        chapter_meta_t *c = &chapters[i];
        REQUIRE(scanf("%u%u%71s%71s", &c->start_ms, &c->end_ms, c->text, c->cues) == 4);
        snprintf(c->id, sizeof c->id, "ch%02d", i+1);
        strcpy(c->title, c->id);
        strcpy(c->audio_id, "main");
        c->audio_duration_ms = in.duration_ms;
    }
    chapter_begin(&load, &primary, chapters);
    while (load.phase != CH_READY) REQUIRE(chapter_step(&load, read_text, no_pages) >= 0);
    REQUIRE(ra_audio_open(".", &in));
    REQUIRE(ra_audio_start_at(0) == 1);
    chapter_view_t *views[] = {&primary, hb_os_alloc(sizeof primary)};
    REQUIRE(views[1]);
    uint32_t first = hb_os_heap_largest();
    uint64_t frames = 0, sample = 0;
    int ci = 0, preparing = 0, worst = 0;
    puts("played_ms,position_ms,max_drift_ms,largest_free,chapter,underruns,starves,segments");
    for (;;) {
        ra_audio_tick();
        ra_audio_state_t st;
        ra_audio_get_state(&st);
        REQUIRE((st.playing || (full && st.ended)) && nV == 1 && !V[0].quiet);
        /* Consume each recorded block once. Keep memory independent of duration. */
        frames += V[0].rec_n;
        V[0].rec_n = V[0].mark_n = 0;
        int elapsed = (int)(frames * 1000 / cfg.out_rate);
        int clock_ms = (int)((g_now_us - V[0].start_us) / 1000);
        /* The last poll can follow the final mixer sample by one worker sleep. */
        REQUIRE(abs(clock_ms - elapsed) <= (st.ended ? 21 : 1));
        int drift = abs(st.pos_ms - elapsed);
        if (drift > worst) worst = drift;
        int next = chapter_at(chapters, count, ci, st.pos_ms);
        if (next != ci) {
            REQUIRE(next == ci + 1 && preparing == next && load.phase == CH_READY);
            ci = next;
        }
        if (ci+1 < count && preparing == ci && chapters[ci+1].start_ms <= st.pos_ms + 20000) {
            preparing++;
            chapter_begin(&load, views[preparing % 2], &chapters[preparing]);
        }
        if (load.phase != CH_READY) REQUIRE(chapter_step(&load, read_text, no_pages) >= 0);
        if (elapsed >= sample || st.ended) {
            ra_audio_perf_t p;
            ra_audio_get_perf(&p);
            printf("%d,%d,%d,%u,%d,%u,%u,%u\n", elapsed, st.pos_ms, worst,
                   hb_os_heap_largest(), ci+1, p.underruns, p.starves, p.seg_prefetched);
            REQUIRE(hb_os_heap_largest() == first && !p.underruns && !p.starves && worst <= 1);
            if (full && st.ended) {
                REQUIRE(frames == (uint64_t)in.total_frames * in.frame_samples);
                REQUIRE(ci == count - 1 && p.seg_prefetched == in.segment_count - 1);
                break;
            }
            if (!full && elapsed >= 7200000) {
                REQUIRE(ci > 0 && p.seg_prefetched > 200);
                break;
            }
            sample += 5000;
        }
        REQUIRE(g_now_us < (uint64_t)(in.duration_ms + 10000) * 1000);
        sim_advance(20000);
    }
    ra_audio_close();
    /* The last faded PCM block is owned by RetailOS until voice drain. */
    for (int i = 0; i < 150 && ra_out_voices_busy(); i++) {
        sim_advance(20000);
        ra_audio_tick();
    }
    REQUIRE(!ra_out_voices_busy());
    hb_os_free(views[1]);
    REQUIRE(hb_os_heap_largest() == sizeof arena);
    return 0;
}
