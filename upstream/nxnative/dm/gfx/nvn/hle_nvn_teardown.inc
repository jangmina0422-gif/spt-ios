void dm_vk_wake_teardown(void);
static void nq_wake_teardown(void);
static pthread_mutex_t acq_mu;
static pthread_cond_t acq_cv;
void dm_gfx_wake_teardown(void) {
    pthread_mutex_lock(&g_susp_mu);
    pthread_cond_broadcast(&g_susp_cv);
    pthread_mutex_unlock(&g_susp_mu);
    pthread_mutex_lock(&acq_mu);
    pthread_cond_broadcast(&acq_cv);
    pthread_mutex_unlock(&acq_mu);
    mtl_wake_teardown();
    nq_wake_teardown();
    dm_vk_wake_teardown();
}

static dispatch_group_t susp_bg_group(void) {
    static dispatch_group_t g __attribute__((section("__DATA,__dm_keep")));
    static dispatch_once_t once __attribute__((section("__DATA,__dm_keep")));
    dispatch_once(&once, ^{ g = dispatch_group_create(); });
    return g;
}
void nvn_hle_wait_suspend(void) {
    dispatch_group_wait(susp_bg_group(), DISPATCH_TIME_FOREVER);
}

static void pk_free_cb(const void *key, const void *value, void *context) {
    (void)key; (void)context;
    free((void *)value);
}

void nvn_hle_teardown(void) {
    nq_teardown();
    pthread_mutex_lock(&g_vp_mu);
    for (int i = 0; i < g_nvp; i++) {
        struct vpool *v = g_vp[i];
        if (!v) continue;
        for (int k = 0; k < v->nsh; k++) vshadow_free(&v->sh[k]);
        if (v->base && v->len) munmap(v->base, v->len);
        for (uint64_t l = 0; l < (v->size + (2u << 20) - 1) >> 21; l++) free(v->pt[l]);
        free(v->pt);
        free(v->log);
        free(v->run);
        free(v->sh);
        free(v);
    }
    free(g_vp); g_vp = NULL; g_nvp = g_cvp = 0;
    atomic_store_explicit(&g_nvp_count, 0, memory_order_release);
    nvn_vp_teardown_extra();
    g_nvun = 0;
    memset(g_vun, 0, sizeof g_vun);
    memset(g_vnote, 0, sizeof g_vnote);
    pthread_mutex_unlock(&g_vp_mu);

    pthread_mutex_lock(&g_hostseg_mu);
    for (int i = 0; i < g_nhostseg; i++) free(g_hostseg[i].mem);
    free(g_hostseg); g_hostseg = NULL; g_nhostseg = g_caphostseg = 0; g_hostseg_bytes = 0;
    atomic_store(&g_hostseg_held, 0);
    pthread_mutex_unlock(&g_hostseg_mu);

    pthread_mutex_lock(&g_ft_poll_mu);
    pthread_mutex_lock(&g_ft_mu);
    free(g_ft); g_ft = NULL; g_nft = g_cft = 0;
    free(g_ft_hit); g_ft_hit = NULL; g_ft_chit = 0;
    g_ft_poll_gen = 0; g_ft_poll_cur = 0; g_ft_poll_left = 0;
    g_ft_poll_up = 0; g_ft_poll_kept = 0;
    g_tex_reinit_warned = 0;
    pthread_mutex_unlock(&g_ft_mu);
    pthread_mutex_unlock(&g_ft_poll_mu);

    pthread_mutex_lock(&g_fl_mu);
    free(g_fl); g_fl = NULL; g_nfl = g_cfl = 0;
    pthread_mutex_unlock(&g_fl_mu);

    pthread_mutex_lock(&g_pk_mu);
    if (g_pk) {
        CFDictionaryApplyFunction(g_pk, pk_free_cb, NULL);
        CFRelease(g_pk);
        g_pk = NULL;
    }
    if (g_program_devices) {
        CFRelease(g_program_devices);
        g_program_devices = NULL;
    }
    pthread_mutex_unlock(&g_pk_mu);

    pthread_mutex_lock(&g_dpool_mu);
    free(g_tpb.ranges);
    free(g_spb.ranges);
    memset(&g_tpb, 0, sizeof g_tpb);
    memset(&g_spb, 0, sizeof g_spb);
    pthread_mutex_unlock(&g_dpool_mu);

    pthread_mutex_lock(&g_rt_mu);
#ifndef RT_STALL_NO_TIMER
    if (g_rt_stall_timer) { dispatch_source_cancel(g_rt_stall_timer); g_rt_stall_timer = NULL; }
    g_rt_stall_inited = 0;
#endif
    g_rt_stall_warn = 0;
    memset(g_rtt, 0, sizeof g_rtt);
    atomic_store(&g_rtt_n, 0);
    atomic_store(&g_rt_frame_ns, 0);
    pthread_mutex_unlock(&g_rt_mu);

    atomic_store(&g_screen_at, 0);
    g_fs_drain = g_fs_drain_late = 0;
    atomic_store(&g_fs_settle_seq, 0);
    g_fs_focus_at = g_fs_settle_at = 0;
    atomic_store(&g_fs_fine, 0);
    atomic_fetch_add(&g_pool_addr_epoch, 1);

    pthread_mutex_lock(&g_reback_mu);
    for (size_t i = 0; i < g_nreback; i++) if (g_reback[i].mem && g_reback[i].alen) munmap(g_reback[i].mem, g_reback[i].alen);
    free(g_reback); g_reback = NULL; g_nreback = g_creback = 0;
    pthread_mutex_unlock(&g_reback_mu);

    atomic_store(&g_acq_wait_ns, 0);
    atomic_store(&g_pq_wait_ns, 0);
    pthread_mutex_lock(&acq_mu);
    g_det_pace = -1; g_det_step = 0; g_det_last = 0;
    g_acq_next_on = -1;
    g_link_hz_was = 0; g_link_rate_was = 0; g_link_rem = 0;
    pthread_cond_broadcast(&acq_cv);
    pthread_mutex_unlock(&acq_mu);
    atomic_store(&g_itv_changes, 0);

    atomic_store(&g_sh_bytes, 0);
    atomic_store(&g_sh_sync, 0);
    atomic_store(&g_sh_wb, 0);
    g_vshadow_off = -1;
    g_sh_sync_seen = 0;

    nvn_hle_wait_suspend();
    pthread_mutex_lock(&g_susp_mu);
    g_susp = 0;
    g_background = 0;
    g_draining = 0;
    g_drain_generation = 0;
    g_inflight_api = 0;
    atomic_store(&g_archive_handoff, 0);
    atomic_store(&g_drain_step, NULL);
    pthread_cond_broadcast(&g_susp_cv);
    pthread_mutex_unlock(&g_susp_mu);

    if (g_tsv) { fclose(g_tsv); g_tsv = NULL; }

    nvn_dirty_teardown();
}
