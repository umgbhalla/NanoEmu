/* Session 2 diagnostic only. Offer a single left-edge ruler after EOF. */
static lv_obj_t *key_prompt;
static unsigned key_index;
static int key_last_y = -1;
static const char *key_names[] = {"Volume +", "Play / Pause", "Volume -"};

static void key_prompt_text(void)
{
    lv_label_set_text_fmt(key_prompt, "Key positions\n\nTap the blue strip\nbeside the centre of\n\n%s",
                          key_names[key_index]);
    lv_obj_align(key_prompt, LV_ALIGN_CENTER, 10, 0);
}

static void key_tapped(lv_event_t *e)
{
    lv_indev_t *input = lv_indev_active();
    if (!input || key_index >= 3) return;
    lv_point_t p;
    lv_indev_get_point(input, &p);
    if (p.x < 0 || p.x >= 32 || p.y <= key_last_y || p.y >= 432) return;
    hb_trace_log("RAKEYY", key_index, (uint32_t)p.y);
    key_last_y = p.y;
    if (++key_index == 3) lv_obj_delete_async(lv_event_get_target(e));
    else key_prompt_text();
}

static void key_positions(void)
{
    static int shown;
    if (shown) return;
    shown = 1;
    lv_obj_t *panel = lv_obj_create(lv_layer_top());
    lv_obj_remove_style_all(panel);
    lv_obj_set_size(panel, 240, 432);
    lv_obj_remove_flag(panel, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_style_bg_color(panel, lv_color_hex(0xffffff), 0);
    lv_obj_set_style_bg_opa(panel, LV_OPA_COVER, 0);
    lv_obj_t *strip = lv_obj_create(panel);
    lv_obj_remove_style_all(strip);
    lv_obj_set_size(strip, 32, 432);
    lv_obj_remove_flag(strip, LV_OBJ_FLAG_CLICKABLE | LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_style_bg_color(strip, lv_color_hex(0x146db0), 0);
    lv_obj_set_style_bg_opa(strip, LV_OPA_COVER, 0);
    key_prompt = lv_label_create(panel);
    lv_obj_set_style_text_color(key_prompt, lv_color_hex(0x19232d), 0);
    lv_obj_set_style_text_align(key_prompt, LV_TEXT_ALIGN_CENTER, 0);
    key_prompt_text();
    lv_obj_add_event_cb(panel, key_tapped, LV_EVENT_CLICKED, NULL);
    hb_trace_log("RAKEYCAL", 0, 3);
}
