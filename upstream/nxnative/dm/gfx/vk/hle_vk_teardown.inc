static pthread_mutex_t g_vk_live_mu = PTHREAD_MUTEX_INITIALIZER;
static CFMutableDictionaryRef g_vk_live;
static void vk_live_add(void *p, void (*dtor)(void *)) {
    if (!p) return;
    pthread_mutex_lock(&g_vk_live_mu);
    if (!g_vk_live) g_vk_live = CFDictionaryCreateMutable(NULL, 0, NULL, NULL);
    CFDictionarySetValue(g_vk_live, p, (const void *)(uintptr_t)dtor);
    pthread_mutex_unlock(&g_vk_live_mu);
}
static int vk_live_del(void *p) {
    if (!p) return 0;
    pthread_mutex_lock(&g_vk_live_mu);
    int had = g_vk_live && CFDictionaryContainsKey(g_vk_live, p);
    if (had) CFDictionaryRemoveValue(g_vk_live, p);
    pthread_mutex_unlock(&g_vk_live_mu);
    return had;
}
static void dtor_mem(void *p) { VkDeviceMemory m = p; m->buf = nil; free(m); }
static void dtor_bview(void *p) { VkBufferView v = p; v->tex = nil; free(v); }
static void dtor_img(void *p) { VkImage im = p; im->tex = nil; free(im->shadow); free(im); }
static void dtor_iview(void *p) { VkImageView v = p; v->tex = nil; free(v); }
static void dtor_samp(void *p) { VkSampler s = p; s->s = nil; s->ref = nil; free(s); }
static void dtor_shmod(void *p) { VkShaderModule m = p; m->fn = m->fn_d = nil; free(m); }
static void dsl_put(VkDescriptorSetLayout L);
static void dtor_dsl(void *p) { dsl_put(p); }
static void dtor_pipe(void *p) {
    VkPipeline pl = p;
    pl->pso = nil; pl->dss = nil; pl->cpso = nil; pl->dss_dyn = nil; ab_free(pl);
    pl->tess_control = nil;
    for (int i = 0; i < 3; i++) pl->tess_vertex[i] = nil;
    for (uint32_t i = 0; i < pl->nset; i++) dsl_put(pl->set[i]);
    if (pl->nviewport > 1) { free(pl->vp); free(pl->sc); }
    free(pl);
}
static void dtor_swap(void *p) {
    VkSwapchainKHR sc = p;
    for (uint32_t i = 0; i < sc->n; i++) if (sc->img[i]) { mtl_ext_tex_release(sc->img[i]->serial); sc->img[i]->tex = nil; free(sc->img[i]); }
    pthread_cond_destroy(&sc->cv);
    pthread_mutex_destroy(&sc->mu);
    free(sc);
}
static void vk_wake_swap_cb(const void *key, const void *value, void *context) {
    (void)context;
    if (value != (const void *)(uintptr_t)dtor_swap || !key) return;
    VkSwapchainKHR sc = (VkSwapchainKHR)key;
    pthread_mutex_lock(&sc->mu);
    pthread_cond_broadcast(&sc->cv);
    pthread_mutex_unlock(&sc->mu);
}

void dm_vk_wake_teardown(void) {
    pthread_mutex_lock(&g_done_mu);
    pthread_cond_broadcast(&g_done_cv);
    pthread_mutex_unlock(&g_done_mu);
    pthread_mutex_lock(&g_vk_live_mu);
    if (g_vk_live) CFDictionaryApplyFunction(g_vk_live, vk_wake_swap_cb, NULL);
    pthread_mutex_unlock(&g_vk_live_mu);
}

static void vk_live_free_cb(const void *key, const void *value, void *context) {
    (void)context;
    void (*dtor)(void *) = (void (*)(void *))(uintptr_t)value;
    if (dtor) dtor((void *)key);
}

static void vk_set_free_cb(const void *value, void *context) {
    (void)context;
    VkDescriptorSet s = (VkDescriptorSet)value;
    if (!s) return;
    for (uint32_t k = 0; k < s->L->total; k++) s->d[k] = (desc_t){0};
    dsl_put(s->L);
    free(s->d);
    free(s);
}

void dm_vk_teardown(void) { @autoreleasepool {
    if (!g_dev) { dm_msl_trailer_teardown(); return; }
    dm_vk_drain();

    pthread_mutex_lock(&g_sets_mu);
    if (g_sets) {
        CFSetApplyFunction(g_sets, vk_set_free_cb, NULL);
        CFRelease(g_sets);
        g_sets = NULL;
    }
    pthread_mutex_unlock(&g_sets_mu);

    pthread_mutex_lock(&g_vk_live_mu);
    if (g_vk_live) {
        CFDictionaryApplyFunction(g_vk_live, vk_live_free_cb, NULL);
        CFRelease(g_vk_live);
        g_vk_live = NULL;
    }
    pthread_mutex_unlock(&g_vk_live_mu);

    pthread_mutex_lock(&g_convmu);
    free(g_conv); g_conv = NULL; g_nconv = g_capconv = 0;
    free(g_conv_tmp); g_conv_tmp = NULL; g_conv_tcap = 0;
    pthread_mutex_unlock(&g_convmu);

    for (int i = 0; i < g_nsh; i++) free(g_sh[i].res);
    free(g_sh); g_sh = NULL; g_nsh = 0;
    g_vk_transfer_psos = nil; g_vk_transfer_lib = nil; g_vk_transfer_write_depth = nil;
    g_vk_transfer_samp[0] = g_vk_transfer_samp[1] = nil;
    g_vk_aclr_cache = nil; g_vk_aclr_lib = nil; g_vk_aclr_failed = 0;
    for (int d = 0; d < 2; d++) for (int s = 0; s < 2; s++) g_vk_aclr_dss[d][s] = nil;
    g_rw_tex_tier = 0; g_ab_tier = 0; g_ab_sampler_limit = 0;
    pthread_mutex_lock(&g_ab_sampler_mu); g_ab_sampler_count = 0; pthread_mutex_unlock(&g_ab_sampler_mu);
    atomic_store(&g_set_gen, 0); g_enc_id = 0;
    atomic_store(&g_n_disp, 0); atomic_store(&g_n_skip, 0); atomic_store(&g_n_skip_disp, 0); atomic_store(&g_n_comp_enc, 0);
    g_fan_ib = nil; g_fan_tris = 0;
    atomic_store(&g_fan_pipes, 0);
    atomic_store(&g_n_resume, 0);
    g_fan_ps = nil; g_fan_failed = 0;
    g_tess_scratch = nil;
    g_next_acq = 0; g_frames = 0;
    g_vk_now_ns = vk_now_default; g_vk_ticket_ready = vk_ticket_ready_default;
    g_vk_ticket_wait = vk_ticket_wait_default; g_vk_sleep_ns = vk_sleep_default;
    g_vk_link_active = mtl_link_active; g_vk_link_wait_tick = mtl_link_wait_tick;
    vk_rt_teardown();
    g_lib = nil;
    dm_msl_trailer_teardown();
    g_ts_set = nil; g_ts_scratch = nil; g_ts_ev = nil; g_ts_ev_val = 0; g_ts_ok = 0;
    for (int i = 0; i < 256; i++) { g_dss_cache[i].dss = nil; g_dss_cache[i].used = 0; g_dss_cache[i].k = (dss_key_t){0}; }
    g_dss_off = nil;
    g_ev = nil;
    g_q = nil;
    g_dev = nil;
} }
