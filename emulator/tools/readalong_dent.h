/* E21. Include in a disposable ReadAlong build only. */
static lv_obj_t *dent_canvas;
static uint32_t dent_pixels[80][6] __attribute__((aligned(32)));
static uint8_t dent_rows[6][80];
static uint32_t dent_t0, dent_step, dent_flushed;

static void dent_flush(const lv_area_t *a)
{
    if (a->x1 == 0 && a->y1 == 75 && a->x2 == 5 && a->y2 == 154)
        ++dent_flushed;
    else
        dent_flushed += 100;
}

static void dent_frame(void)
{
    static const uint8_t depth[6] = {1, 3, 4, 3, 1, 0};
    static const uint8_t when[6] = {0, 33, 88, 135, 184, 233};
    if (dent_step >= 6 || !s_audio_active) return;
    ra_audio_state_t a;
    if (!ra_refill_get_state(&a) || !a.playing || a.pos_ms < 6000) return;
    if (!dent_canvas) {
        /* Preset at y=115. Smooth shoulders over 23 rows, 26 flat rows. */
        for (int step = 0; step < 6; ++step) {
            for (int y = 0; y < 80; ++y) {
                int r = y < 40 ? y : 79 - y;
                int t = r < 4 ? 0 : r > 27 ? 23 : r - 4;
                dent_rows[step][y] = (depth[step] * t * t * (69 - 2*t) + 6083) / 12167;
            }
        }
        dent_canvas = lv_canvas_create(lv_layer_top());
        lv_canvas_set_buffer(dent_canvas, dent_pixels, 6, 80, LV_COLOR_FORMAT_ARGB8888);
        lv_obj_set_pos(dent_canvas, 0, 75);
        lv_obj_remove_flag(dent_canvas, LV_OBJ_FLAG_CLICKABLE);
        lv_refr_now(NULL);
        dent_t0 = hb_time_uptime_ms();
        return;
    }
    if (hb_time_uptime_ms() - dent_t0 < when[dent_step]) return;
    dent_flushed = 0;
    uint32_t start = hb_time_uptime_us();
    for (int y = 0; y < 80; ++y)
        for (int x = 0; x < 6; ++x)
            dent_pixels[y][x] = x < dent_rows[dent_step][y] ? 0xff000000u : 0;
    lv_obj_invalidate(dent_canvas);
    lv_refr_now(NULL);
    uint32_t us = hb_time_uptime_us() - start;
    hb_trace_log("RADENT", (++dent_step << 16) | dent_flushed, us);
}
