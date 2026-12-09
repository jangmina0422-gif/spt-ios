static void pair_cmp_init(void) {
    os_unfair_lock_lock(&g_pair_cmp_lk);
    if (!g_pair_cmp_done) {
        g_pair_cmp_done = 1;
        NSError *e = nil; id<MTLLibrary> lib = host_lib("pair", &e); const char *fn[3] = {"pair_cmp_f", "pair_cmp_u", "pair_cmp_i"};
        for (int i = 0; i < 3 && lib; i++) { id<MTLFunction> f = [lib newFunctionWithName:@(fn[i])]; g_pair_cmp_ps[i] = f ? dev_cps(f, &e) : nil; }
    }
    os_unfair_lock_unlock(&g_pair_cmp_lk);
}

void mtl_wake_teardown(void) {
    atomic_store(&g_present_discard, 1);
    pthread_mutex_lock(&g_pq_mu);
    pthread_cond_broadcast(&g_pq_cv);
    pthread_mutex_unlock(&g_pq_mu);
    pthread_mutex_lock(&g_link_mu);
    pthread_cond_broadcast(&g_link_cv);
    pthread_mutex_unlock(&g_link_mu);
}

void dm_vk_teardown(void);
void dm_gl_teardown(void);
void nvn_hle_teardown(void);
void nvn_hle_wait_suspend(void);

static void pkg_share_pool_free(void *v) {
    nvn_hmap *pm = v;
    if (!pm) return;
    nvn_hm_clear(pm, hm_rel);
    free(pm);
}

static void cpu_pool_free_cb(void *v) {
    cpu_pool *cp = v;
    if (!cp) return;
    nvn_hm_clear(&cp->live, NULL);
    nvn_hm_clear(&cp->retired, NULL);
    nvn_hm_clear(&cp->unc, free);
    free(cp);
}

void dm_gfx_teardown(void) { @autoreleasepool {
    atomic_store(&g_gfx_teardown, 1);
    atomic_fetch_add(&g_defer_gen, 1);
    mtl_present_discard(1);
    nvn_hle_wait_suspend();
    if (g_mp_src) {
        dispatch_source_cancel(g_mp_src);
        g_mp_src = nil;
        dispatch_sync(mp_queue(), ^{});
    }
    mtl_warm_stop();
    pthread_mutex_lock(&g_fn_mu);
    pthread_cond_broadcast(&g_fn_cv);
    pthread_mutex_unlock(&g_fn_mu);
    pthread_mutex_lock(&g_pp_mu);
    pthread_cond_broadcast(&g_pp_cv);
    pthread_mutex_unlock(&g_pp_mu);
    mtl_wake_teardown();
    dispatch_group_wait(bg_group(), DISPATCH_TIME_FOREVER);

    if (g_q) {
        if (on_sub_thread()) up_flush();
        rec_drain();
        id<MTLCommandBuffer> cb = cl_cb();   // names the residency sets, as every command buffer the layer commits (res_name)
        [cb commit];
        [cb waitUntilCompleted];
    } else {
        rec_drain();
    }
    if (g_present_readbacks) dispatch_group_wait(g_present_readbacks, DISPATCH_TIME_FOREVER);
    if (g_dev) {
        mtl_finish_gpu();
        snap_drain(1);
    }
    if (g_feedback_q) dispatch_sync(g_feedback_q, ^{});
    dispatch_sync(res_commit_q(), ^{});
    arch_flush_wait();
    if (g_arch_q) dispatch_sync(g_arch_q, ^{});
    g_arch_batch = nil; g_arch_ser_batch = ARCH_SER_BATCH;
    atomic_store(&g_arch_batching, 0); atomic_store(&g_arch_flush_gen, 0);

    pthread_mutex_lock(&g_pq_mu);
    while (g_link_started && !g_link_rl) pthread_cond_wait(&g_pq_cv, &g_pq_mu);
    CFRunLoopRef rl = g_link_rl ? (CFRunLoopRef)CFRetain(g_link_rl) : NULL;
    CAMetalDisplayLink *link = g_link;
    g_link = nil;
    pthread_t link_th = g_link_th;
    int link_th_valid = g_link_th_valid;
    g_link_th_valid = 0;
    pthread_mutex_unlock(&g_pq_mu);
    if (rl) {
        CFRunLoopPerformBlock(rl, kCFRunLoopDefaultMode, ^{
            [link invalidate];
            pthread_mutex_lock(&g_pq_mu);
            g_link_owns_layer = 0;
            pthread_cond_broadcast(&g_pq_cv);
            pthread_mutex_unlock(&g_pq_mu);
            CFRunLoopStop(rl);
        });
        CFRunLoopWakeUp(rl);
        CFRelease(rl);
    }
    if (link_th_valid) pthread_join(link_th, NULL);
    pthread_mutex_lock(&g_pq_mu);
    g_link_rl = NULL;
    g_link_started = 0;
    pthread_mutex_unlock(&g_pq_mu);

    if (g_present_started) {
        pthread_mutex_lock(&g_pq_mu);
        g_present_stop = 1;
        pthread_cond_broadcast(&g_pq_cv);
        pthread_mutex_unlock(&g_pq_mu);
        pthread_join(g_present_th, NULL);
        g_present_started = 0;
        g_present_stop = 0;
    }
    atomic_store(&g_rec_frame, 0);
    atomic_store(&g_seen_frame, 0);
    atomic_store(&g_pres_seen, 0);
    pthread_mutex_lock(&g_pq_mu);
    fg_owe_clear_locked();
    for (uint64_t k = g_pq_read + 1; k <= g_pq_in; k++) pq_drop_item(&g_pq[(k - 1) % PQ]);
    memset(g_pq, 0, sizeof g_pq);
    g_ext_retire = nil;
    g_pq_inflight = 0;
    g_fg_shown = 0; g_fg_owing = 0; g_fg_late = 0;
    g_fg_steady = 0; g_fg_starved = 0; g_fg_paused_late = 0; g_fg_paused_behind = 0;
    pthread_mutex_unlock(&g_pq_mu);
    dm_gfx_capture_next(NULL, NULL);
    pthread_mutex_lock(&g_shotq_mu);
    g_grab_cb = nil; g_cap_id = 0;
    memset(g_shotq, 0, sizeof g_shotq); g_nshotq = 0;
    pthread_mutex_unlock(&g_shotq_mu);

    rec_teardown();
    live_teardown();
    geo_teardown();
    tess_teardown();
    ndve_teardown();
    wl_teardown();
    tf_teardown();
    dm_vk_teardown();
    dm_gl_teardown();
    nvn_hle_teardown();

    os_unfair_lock_lock(&g_rmu);
    for (int i = 0; i < g_ntreg; i++) treg_drop_views(&g_treg[i]);
    free(g_treg); g_treg = NULL; g_ntreg = 0;
    free(g_treg_transient); g_treg_transient = NULL; g_ntreg_transient = g_treg_transient_cap = 0;
    free(g_treg_sp); g_treg_sp = NULL; g_ntreg_sp = g_treg_sp_cap = 0; g_sp_noted = 0;
    memset(g_seen_done, 0, sizeof g_seen_done); g_seen_sub = ~0ull;
    memset(g_seen_typed, 0, sizeof g_seen_typed);
    memset(g_pool_tlog, 0, sizeof g_pool_tlog); g_pool_tlog_n = 0;
    for (int i = 0; i < g_nsreg; i++) {
        if (g_sview[i]) CFRelease(g_sview[i]);
        if (g_sview_w[i]) CFRelease(g_sview_w[i]);
        if (g_sview_u && g_sview_u[i]) CFRelease(g_sview_u[i]);
        if (g_sview_wu && g_sview_wu[i]) CFRelease(g_sview_wu[i]);
    }
    free(g_sreg); free(g_sreg_ok); free(g_sview); free(g_srid); free(g_sview_w); free(g_srid_w); free(g_sview_u); free(g_srid_u); free(g_sview_wu); free(g_srid_wu); free(g_sbk);
    g_sreg = NULL; g_sreg_ok = NULL; g_sview = NULL; g_srid = NULL; g_sview_w = NULL; g_srid_w = NULL; g_sview_u = NULL; g_srid_u = NULL; g_sview_wu = NULL; g_srid_wu = NULL; g_sbk = NULL; g_nsreg = 0;
    g_samp_zero = nil; g_samp_zero_rid = 0; g_samp_zero_u = nil; g_samp_zero_u_rid = 0;
    memset(g_tb2_stage, 0, sizeof g_tb2_stage);
    tb2_gone_clear();
    nvn_hm_clear(&g_vc, vc_set_free);
    nvn_hm_clear(&g_treg_serial, NULL);
    os_unfair_lock_unlock(&g_rmu);

    os_unfair_lock_lock(&g_tu_lk);
    nvn_hm_clear(&g_tu, free);
    nvn_hm_clear(&g_tu_gone, NULL);
    g_tu_now = 1; g_tu_pass_no = 0; g_tu_last = 0; g_tu_remade = 0;
    g_tu_n = g_tu_bytes = g_tu_serials = g_tu_pinned = g_tu_ns = g_tu_passes = 0;
    os_unfair_lock_unlock(&g_tu_lk);

    own_teardown();

    pthread_mutex_lock(&g_smu);
    nvn_hm_clear(&g_pkg_share, pkg_share_pool_free);
    nvn_hm_clear(&g_image_desc, free);
    pthread_mutex_unlock(&g_smu);

    g_tpool_n = 0;
    g_stat_tex_oob = 0;
    g_spool_n = 0;
    g_stat_samp_oob = 0;
    g_nsps = 0; g_sps_lost = 0;
    memset(g_sp_src, 0, sizeof g_sp_src); g_nsp_src = 0; g_sp_src_seq = 0;

    pthread_mutex_lock(&g_cpu_tex_mu);
    nvn_hm_clear(&g_cpu_pools, cpu_pool_free_cb);
    g_cpu_tex_n = 0;
    pthread_mutex_unlock(&g_cpu_tex_mu);
    nvn_hm_clear(&g_vbuf_unaligned, free);
    nvn_hm_clear(&g_vk, vk_free);
    memset(g_vk_list, 0, sizeof g_vk_list);
    g_vk_n = 0; g_vk_bytes = 0; g_vk_lo = UINT64_MAX; g_vk_hi = 0; g_vk_swept = 0;
    ir_clear();
    for (int l = 0; l < 2; l++) { free(g_ir_lv[l].order); g_ir_lv[l].order = NULL; g_ir_lv[l].order_cap = 0; }
    free(g_ir_nodes); g_ir_nodes = NULL; g_ir_node_cap = 0;
    g_ir_cand = g_vc_stat = g_vc_conv = g_vc_whole = g_vc_checks = g_vc_bad = 0;
    nvn_hm_clear(&g_pso, hm_rel);
    nvn_hm_clear(&g_dss, hm_rel);
    nvn_hm_clear(&g_pso_fail, hm_rel);
    os_unfair_lock_lock(&g_pbase_lock);
    nvn_hm_clear(&g_pbase, hm_rel);
    nvn_hm_clear(&g_pbase_arch, NULL);
    nvn_hm_clear(&g_pbase_miss, hm_rel);
    nvn_hm_clear(&g_pbase_pending, hm_rel);
    os_unfair_lock_unlock(&g_pbase_lock);
    nvn_hm_clear(&g_pso_hy, hm_rel);
    nvn_hm_clear(&g_pso_pull_fail, hm_rel);
    nvn_hm_clear(&g_demand_rec, NULL);
    nvn_hm_clear(&g_pp_easy, hm_rel);
    nvn_hm_clear(&g_pp_looked, hm_rel);
    nvn_hm_clear(&g_cps, hm_rel);
    nvn_hm_clear(&g_pool_ds, NULL);
    nvn_hm_clear(&g_pool_ds_loc, NULL); g_pool_ds_gen = 0;
    nvn_hm_clear(&g_arch_ix, NULL);

    os_unfair_lock_lock(&g_fn4_lock); g_fn4 = nil; os_unfair_lock_unlock(&g_fn4_lock);
    os_unfair_lock_lock(&g_fn_dev_lock); g_fn_dev = nil; os_unfair_lock_unlock(&g_fn_dev_lock);
    os_unfair_lock_lock(&g_fn_off_lock); g_fn_off = nil; os_unfair_lock_unlock(&g_fn_off_lock);
    os_unfair_lock_lock(&g_mfx_word_lock); g_mfx_word = nil; os_unfair_lock_unlock(&g_mfx_word_lock);
    g_bc_alias_st = nil; g_bc_alias_n = 0;
    os_unfair_lock_lock(&g_bcp_lk); nvn_hm_clear(&g_bcp_idx, free); os_unfair_lock_unlock(&g_bcp_lk);   // the compressed-alias pairs' index (bcp_idx)
    g_bcp_copies = g_bcp_fills = g_bcp_ups = 0;
    free(g_pre_later); g_pre_later = NULL; g_pre_later_n = g_pre_later_cap = 0; g_pre_deferred = 0;   // pairs the prebuild put back (pre_later_put)
    g_t2t_depth_plane = nil;
    g_t2t_trace_tb = nil; g_t2t_trace_tn = 0;
    for (int i = 0; i < 4; i++) g_msaa_stage[i] = nil;
    g_msaa_stage_n = 0;
    g_dummy_buf = nil; g_dummy_buf_gpu = 0;
    for (int i = 0; i < DMY_NT; i++) for (int j = 0; j < 4; j++) { g_dummy_tex_cache[i][j] = nil; g_dummy_img_cache[i][j] = nil; }
    for (int j = 0; j < 4; j++) g_dummy_tbuf_cache[j] = nil;
    for (int i = 0; i < 8; i++) for (int j = 0; j < 3; j++) g_dummy_atomic_cache[i][j] = nil;
    memset(g_dummy_tex_rid, 0, sizeof g_dummy_tex_rid);
    memset(g_dummy_img_rid, 0, sizeof g_dummy_img_rid);
    memset(g_dummy_tbuf_rid, 0, sizeof g_dummy_tbuf_rid);
    for (int i = 0; i < IMG_POOLS; i++) {
        g_ipool[i].buf = nil;
        g_ipool[i].dtt = g_ipool[i].dpf = g_ipool[i].rw = g_ipool[i].base = 0;
        g_ipool[i].rg = g_ipool[i].sg = g_ipool[i].sub = g_ipool[i].gpu = 0;
    }
    g_ipool_next = 0;
    free(g_ipool_ids); g_ipool_ids = NULL; g_ipool_nids = g_ipool_cap = 0; g_ipool_ids_rg = 0;
    for (int i = 0; i < IMG_POOLS; i++) { free(g_iprep[i].bcp_ids); g_iprep[i] = (img_prep_ent){0}; }
    g_iprep_next = 0;
    free(g_img_prep_ids); g_img_prep_ids = NULL; g_img_prep_cap = 0;
    g_vbuf_zero_gpu = 0; g_vbuf_clean_pgen = 0;
    memset(g_vbm, 0, sizeof g_vbm);
    memset(g_vbp, 0, sizeof g_vbp);
    memset(g_ibm, 0, sizeof g_ibm);
    g_vbuf_prefix_mask = 0; memset(g_vbuf_prefix_bytes, 0, sizeof g_vbuf_prefix_bytes);
    g_rb_swap_ps = nil; g_rb_swap_failed = 0;

    for (int i = 0; i < PSO_PEND_MAX; i++) { g_pp[i].ps = nil; g_pp[i].d = nil; g_pp[i].used = g_pp[i].done = g_pp[i].run = 0; }
    for (int i = 0; i < g_sm_amp_n; i++) g_sm_amp[i].ps = nil;
    g_sm_amp_n = 0;
    for (int i = 0; i < g_fb_tp_n; i++) g_fb_tp[i].ps = nil;
    g_fb_tp_n = 0;

    pthread_mutex_lock(&g_mu);
    for (int i = 0; i < g_nbig; i++) { free(g_big[i].chunk); g_big[i].chunk = NULL; }
    g_nbig = 0;
    atomic_store(&g_big_chunked_n, 0);
    os_unfair_lock_lock(&g_big_retire_lk);
    g_big_retire = nil;
    atomic_store(&g_big_retire_n, 0);
    os_unfair_lock_unlock(&g_big_retire_lk);
    free(g_pools); g_pools = NULL; g_npool = g_cap = 0;
    free(g_pidx); g_pidx = NULL; g_pidx_cap = 0;
    free(g_addr); g_addr = NULL; g_naddr = g_addr_cap = 0;
    g_keep = nil;
    g_dead_pools = nil;
    atomic_store(&g_sparse_n, 0);
    atomic_fetch_add(&g_pool_gen, 1);
    pthread_mutex_unlock(&g_mu);

    for (int i = 0; i < POOL_SNAPS; i++) {
        free(g_psnap[i].dead.v);
        free(g_psnap[i].trans.v);
        g_psnap[i] = (pool_snap){0};
        free(g_plog[i].at);
        free(g_plog[i].v);
        g_plog[i] = (typeof(g_plog[0])){0};
    }
    if (g_pool_fallback_buf) { res_remove(g_pool_fallback_buf); g_pool_fallback_buf = nil; }
    memset(g_pool_fallback_ready, 0, sizeof g_pool_fallback_ready);
    for (int i = 0; i < SBUF_MAPS; i++) {
        if (g_sbuf_maps[i].pages) res_remove(g_sbuf_maps[i].pages);
        g_sbuf_maps[i] = (typeof(g_sbuf_maps[0])){0};
    }
    for (int i = 0; i < POOL_SPARE_MAX; i++) g_pool_spare[i] = (pool_spare){0};
    g_npool_spare = 0; g_pool_spare_bytes = 0;
    for (int k = 0; k < 2; k++) { free(g_pids[k].stamp); g_pids[k].stamp = NULL; g_pids[k].cap = 0; }
    for (int i = 0; i < HTAB_SNAPS; i++) {
        free(g_htab[i].copy);
        free(g_htab[i].ser);
        g_htab[i] = (htab_snap){0};
    }
    g_htab_last = NULL;
    g_mrun.n = 0;
    g_pass_swst = 0; g_pass_vbar = 0; g_pass_fb_bar = 0; g_rt_sub = 0; g_rt_sub_n = 0; g_rt_sub_ever = 0; memset(&g_rt_super, 0, sizeof g_rt_super);
    for (int i = 0; i < 32; i++) g_draw_copy[i] = (draw_copy){0};
    g_ndraw_copy = 0; g_draw_copy_ib = 0; g_draw_copy_pool_gen = 0;
    atomic_store(&g_copy_cut_on, -1);
    g_up_cpu_count = 0;
    memset(g_bcp_pend, 0, sizeof g_bcp_pend); g_nbcp = 0;
    g_ser_wait_ms = SER_WAIT_MS; g_ser_tool_wait_ms = SER_TOOL_WAIT_MS;
    t_present_origin_ll = 0;
    for (int i = 0; i < RG_BUFS; i++) { free(g_rg_buf[i]); g_rg_buf[i] = NULL; g_rg_cap[i] = 0; }
    g_rg_next = 0; g_rg_redirect = NULL; g_rg_runs = 0; g_rg_segs = 0;
    g_rop_f16_hw_rtz = 0; g_vbar_pass_m = -1; g_rop_on = -1; g_rop_f16_ov = -2;
    g_rtsub_m = -1; g_sm_m = -1; g_sm_mrt_m = -1; g_rg_mode = -1;
    vis_clear(); free(g_vs); g_vs = NULL; g_vscap = 0;
    for (int i = 0; i < VIS_RING; i++) { g_vis_ring[i].buf = nil; g_vis_ring[i].fence = 0; }
    g_vis_ring_n = 0; g_vis_ring_i = -1; g_vis = nil;

    free(g_post); g_post = NULL; g_npost = g_postcap = 0;
    for (int i = 0; i < POST_RING; i++) { free(g_postr[i].ops); g_postr[i].ops = NULL; g_postr[i].n = 0; }
    for (int i = 0; i < g_nup_blits; i++) { g_up_blits[i].src = nil; g_up_blits[i].dst = nil; }
    free(g_up_blits); g_up_blits = NULL; g_nup_blits = g_up_blitcap = 0;
    free(g_up_decs); g_up_decs = NULL; g_nup_decs = g_up_deccap = 0;
    free(g_up_asts); g_up_asts = NULL; g_nup_asts = g_up_astcap = 0;
    g_up_ebar = 0;
    g_bca_ps = nil; g_bca_failed = 0;
    g_bcd_ps = nil; g_bcd_failed = 0;
    g_a2u_ps = nil; g_a2u_at = nil; g_a2u_failed = 0;
    if (g_zero_buf) { res_remove(g_zero_buf); g_zero_buf = nil; }
    g_zero_buf_n = 0;
    if (g_astc_zero_buf) { res_remove(g_astc_zero_buf); g_astc_zero_buf = nil; }
    pthread_mutex_lock(&g_keep_mu);
    free(g_keep_keys); g_keep_keys = NULL; atomic_store_explicit(&g_keep_n, 0, memory_order_release);
    nvn_hm_clear(&g_keep_dec, NULL);
    pthread_mutex_unlock(&g_keep_mu);
    atomic_store(&g_keep_lookups, 0); atomic_store(&g_keep_hits, 0);
    free(g_sp_free); g_sp_free = NULL; g_sp_nfree = g_sp_freecap = 0;
    free(g_sp_late); g_sp_late = NULL; g_sp_nlate = g_sp_latecap = 0;
    free(g_sp_tl); g_sp_tl = NULL; g_sp_ntl = 0;
    free(g_sp_ph); g_sp_ph = NULL; g_sp_phcap = g_sp_phn = 0;
    free(g_sp_notes_r); g_sp_notes_r = NULL;
    free(g_sp_notes_pr); g_sp_notes_pr = NULL;
    free(g_sp_notes_ser); g_sp_notes_ser = NULL; g_sp_notes_ser_cap = 0;
    free(g_gmem_slots); g_gmem_slots = NULL; g_gmem_nslots = g_gmem_cslots = 0;
    free(g_cbs); g_cbs = NULL; g_cbs_n = g_cbs_cap = 0;
    free(g_cbs_tally); g_cbs_tally = NULL; g_cbs_tally_n = g_cbs_tally_cap = 0;
    pthread_mutex_lock(&g_cbs_mu);
    for (uint32_t i = 0; i < CBS_FLY; i++) { free(g_cbs_fly[i].l); g_cbs_fly[i].l = NULL; g_cbs_fly[i].fence = 0; }
    g_cbs_fly_i = 0;
    memset(g_ind_fly, 0, sizeof g_ind_fly);
    g_ind_fly_i = 0;
    pthread_mutex_unlock(&g_cbs_mu);
    free(g_sbwp); g_sbwp = NULL;
    free(g_sbw_list); g_sbw_list = NULL;
    g_sbw_cap = g_sbw_shift = g_nsbw = 0; g_sbw_over = 0;
    free(g_hw_sub); g_hw_sub = NULL; g_nhw_sub = g_hw_cap = 0; g_hw_sub_lo = g_hw_sub_hi = 0;
    free(g_pend_lo); free(g_pend_hi); free(g_pend_kind); free(g_pend_upd); free(g_upd);
    g_pend_lo = NULL; g_pend_hi = NULL; g_pend_kind = NULL; g_pend_upd = NULL; g_upd = NULL;
    g_npend = g_pend_over = g_pend_cap = g_nupd = 0;
    free(g_pend_node); free(g_ubp_idx);
    g_pend_node = NULL; g_ubp_idx = NULL;
    g_npnode = g_pnode_cap = 0;
    g_pend_lv = 0;
    memset(g_pend_hgen, 0, sizeof g_pend_hgen);
    g_pend_gen = 1;
    free(g_ubwp); g_ubwp = NULL; g_ubwp_cap = g_ubwp_n = g_ubwp_all = 0;
    memset(g_ubwp_wide, 0, sizeof g_ubwp_wide); g_ubwp_nwide = 0;
    free(g_um); g_um = NULL;
    rc_forget();
    seg_clk_put(g_sclk); g_sclk = NULL;
    memset(g_gwx, 0, sizeof g_gwx);
    memset(g_gwr, 0, sizeof g_gwr);
    memset(g_gww, 0, sizeof g_gww);
    g_gw_all = 0;
    memset(g_mdx, 0, sizeof g_mdx); g_mdx_n = 0; g_mdx_tag = 1; g_mdx_ep = ~0ull; g_mdx_sub = 0;
    g_mdx_runs = g_mdx_splits = g_mdx_draws = g_mdx_fast = g_mdx_pre = 0; g_mdx_wr = ~0ull; g_mdx_range = NULL; g_mdx_stop = NULL; g_mdx_epoch = 0;

    msl_image_reset();
    dm_msl_trailer_teardown();

    g_shmap = nil; g_shmap_path = nil; g_msl_dir = nil;
    g_shcache = nil; g_builtin = nil; g_builtin_lib = nil;
    rtp_teardown();
    g_c1_banks = nil; g_c1_full = nil; g_c1_full_valid = 0; g_cb_ext = nil;
    g_warm_items = nil; g_warm_dict = nil; g_warm_loads = nil;
    g_pso_user_seen = nil; g_progpf_seen = nil; g_hy_kick_set = nil;
    g_pre_known = nil; g_pre_fails = nil; g_pre_nolib_file = nil; g_pre_nolib = 0;
    g_arch_bundles = nil; g_arch_bundle_whole = 1; g_bundle_dir = nil; g_arch_dir = nil;
    g_shlib = nil; g_sib_libs = nil;
    for (int i = 0; i < 4; i++) { g_fb_src[i] = nil; g_fb_use[i] = nil; g_fb_rid[i] = 0; g_fb_dtt[i] = 0; }
    g_fb_n = 0; g_fb_rebind = 0; g_fb_seq = 0; g_fb_count = 0;
    atomic_store(&g_has_rect_tex, 0);
    {
        pthread_mutex_lock(&g_ubq_mu);
        b2tq_slab *b2tq_drop = g_b2tq_pool;
        g_b2tq_pool = NULL; g_b2tq_cur = NULL;
        g_b2tq_slabs_live = 0; g_b2tq_live_bytes = 0; g_b2tq_slabs_made = 0;
        g_b2ts_used = 0; g_b2ts_gpu = 0;
        mtl_b2tq *b2tq_a = g_b2tq_active; g_b2tq_active = NULL;
        mtl_b2tq *b2tq_f = g_b2tq_free; g_b2tq_free = NULL; g_b2tq_nfree = 0;
        g_b2tq_cur_tab = NULL; g_b2tq_cur_base = NULL;
        pthread_mutex_unlock(&g_ubq_mu);
        b2tq_drop_list(b2tq_drop);
        for (mtl_b2tq *t = b2tq_a, *nx; t; t = nx) { nx = t->active_next; free(t->ent); free(t->slabs); free(t); }
        for (mtl_b2tq *t = b2tq_f, *nx; t; t = nx) { nx = t->free_next; free(t->ent); free(t->slabs); free(t); }
    }
    g_arch4 = nil; g_arch4p = nil; g_arch_ixf = nil; g_arch_run = nil; g_compact_files = nil; g_arch_opened = nil;
    atomic_store(&g_pkg_edge_allocs, 0); atomic_store(&g_pkg_edge_bytes, 0); atomic_store(&g_pkg_edge_peak_bytes, 0);
    atomic_store(&g_pkg_edge_fails, 0); atomic_store(&g_pkg_edge_fail_bytes, 0);
    atomic_store(&g_lib_data_n, 0); atomic_store(&g_lib_data_bytes, 0);
    atomic_store(&g_lib_data_fails, 0); atomic_store(&g_lib_data_fail_bytes, 0);
    free(g_compact_state); g_compact_state = NULL;
    g_compact_enabled = 0;
    atomic_store(&g_compact_bases, 0);
    atomic_store(&g_compact_ns, 0);
    atomic_store(&g_compacted, 0);
    atomic_store(&g_compact_periods, 0);
    atomic_store(&g_compact_closed, 0);
    atomic_store(&g_compact_bad, 0);
    atomic_store(&g_compact_harvests, 0);
    g_ep = nil; g_arch_q = nil; g_arch_pending = nil;
    res_remove(g_fx_present.in); res_remove(g_fx_present.out);
    g_fx_present = (fx_state){0};
    g_fx_mode = -1;
    for (int i = 0; i < UP_MFX_SCALERS; i++) {
        res_remove(g_up_mfx[i].in);
        res_remove(g_up_mfx[i].out);
        res_remove(g_up_mfx[i].read);
        g_up_mfx[i] = (up_mfx_scaler){0};
    }
    g_up_mfx_use = 0; g_up_mfx_n = 0; g_up_mfx_kept = 0;
    g_up_mfx_straight[0] = g_up_mfx_straight[1] = 0;
    g_up_mfx_on = -1; g_up_mfx_mode = 0;
    os_unfair_lock_lock(&g_pair_cmp_lk);
    for (int i = 0; i < 3; i++) g_pair_cmp_ps[i] = nil;
    g_pair_cmp_done = 0;
    os_unfair_lock_unlock(&g_pair_cmp_lk);
    pthread_mutex_lock(&g_movie_mu);
    for (uint32_t p = 0; p < g_movie_pools.cap; p++) {
        nvn_hmap *pm = g_movie_pools.vals[p];
        if (!pm) continue;
        for (uint32_t i = 0; i < pm->cap; i++) if (pm->vals[i]) movie_free_detached(pm->vals[i]);
        free(pm->keys); free(pm->vals); free(pm);
    }
    nvn_hm_clear(&g_movie_pools, NULL);
    atomic_store(&g_movie_live_n, 0);
    atomic_store(&g_movie_gen, 0);
    g_movie_trim_last = 0;
    memset(g_movie_kept, 0, sizeof g_movie_kept);
    g_nmovie_kept = 0;
    pthread_mutex_unlock(&g_movie_mu);
    os_unfair_lock_lock(&g_ua_reg_lk);
    nvn_hm_clear(&g_ua_reg, free);
    os_unfair_lock_unlock(&g_ua_reg_lk);
    nvn_hm_clear(&g_ua_wr, free);
    memset(g_ua_bits, 0, sizeof g_ua_bits);
    free(g_ua_hot); g_ua_hot = NULL; g_ua_hot_words = 0; g_ua_hot_n = 0;
    memset(g_ua_reg_ev, 0, sizeof g_ua_reg_ev); g_nua_reg_ev = 0; g_ua_reg_ev_over = 0;
    atomic_store(&g_ua_reg_gen, 0);
    g_ua_reg_seen = 0;
    g_ua_gen = 0;
    free(g_ua_bdirty); g_ua_bdirty = NULL; g_nua_bdirty = g_cua_bdirty = 0;
    free(g_ua_drops); g_ua_drops = NULL; g_nua_drops = g_cua_drops = 0;
    g_ua_drop_n = 0;
    memset(g_ua_pend, 0, sizeof g_ua_pend); g_nua_pend = 0;
    g_ua_rp_draws = 0; g_ua_rp_bar = 0;
    atomic_store(&g_ua_copies, 0);
    atomic_store(&g_ua_zero_fills, 0);
    memset(g_ua_copies_by, 0, sizeof g_ua_copies_by);
    g_fbd_mode = -1; g_fbd_any = 0;
    g_fbd_snaps = g_fbd_whole = g_fbd_rects = g_fbd_none = g_fbd_bytes = g_fbd_bytes_whole = 0;
    g_res_late = 0; g_res_missing = 0;
    memset(g_prun, 0, sizeof g_prun); atomic_store(&g_prun_gen, 0); g_prun_noted = 0; g_tb2_gone_n = 0;
    for (want_list *w = &g_bf_want; w; w = w == &g_bf_want ? &g_missing_want : NULL) {
        pthread_mutex_lock(&w->mu);
        free(w->tab); w->tab = NULL; w->n = w->cap = 0; w->has0 = w->loaded = w->torn = w->warned = 0;
        pthread_mutex_unlock(&w->mu);
    }
    g_fam_nocomp = -1;
    g_aniso_floor = -1;
    os_unfair_lock_lock(&g_mwa_lk); g_mwa_on = -1; os_unfair_lock_unlock(&g_mwa_lk);
    atomic_store(&g_mtk_arch, 0); atomic_store(&g_mtk_built, 0); atomic_store(&g_mtk_dev, 0);
    g_warm_claim_shaders = g_warm_claim_rps = g_warm_claim_cps = 0;
    if (g_pso_record) { fclose(g_pso_record); g_pso_record = NULL; }
    g_pso_record_checked = 0;
    if (g_pso_user) { fclose(g_pso_user); g_pso_user = NULL; }
    g_pso_user_checked = 0;
    g_comp4 = nil; g_dlss_comp = nil; g_fx_comp = nil;

    g_arenas = nil; g_sub_arenas = nil; g_cur_arena = nil;
    g_sp_heaps = nil; g_gml_free = nil; g_gmem_buf = nil; g_seen_buf = nil;
    g_quad_ib = nil; g_fan_ib = nil;
    g_up_texs = nil; g_up_views = nil; g_up_keep = nil; g_up_old = nil;
    g_up_block = nil; g_up_pblock = nil; g_ubs_buf = nil;
    memset(g_ubs, 0, sizeof g_ubs);
    g_tbs_blk = nil; g_tbs_off = 0; g_tbs_views = nil;
    memset(g_tbs_cache, 0, sizeof g_tbs_cache);
    g_c0_dim_buf = nil; g_c0_dim_off = 0;
    g_l3_gpu_leaks = nil;
    for (int i = 0; i < 3; i++) {
        g_up_slot_blk[i] = nil; g_up_slot_over[i] = nil;
        g_up_alloc4[i] = nil;
        g_pring[i].tex = nil; g_pring[i].view = nil; g_pring[i].cb = nil;
    }
    for (int i = 0; i < 6; i++) {
        g_present_alloc4[i] = nil; g_present_cb[i] = nil; g_present_uv[i] = nil;
    }
    g_pring_ev = nil; g_pres_ev = nil; g_pq4 = nil;
    atomic_store(&g_snap_bytes, 0);
    g_up_src_bytes = 0; g_up_src_budget = SIZE_MAX;
    g_up_idle_ns = -1; g_up_idle_report = 0; g_up_idle_said_ns = 0;
    memset(g_up_idle_slot, 0, sizeof g_up_idle_slot);
    memset(g_up_slot_want, 0, sizeof g_up_slot_want);
    g_up_idle_n = g_up_idle_bytes = g_up_blocks_new = 0;
    for (int i = 0; i < ALLOC_MAX; i++) g_alloc4[i] = nil;
    g_alloc_n = g_alloc_cur = 0;
    for (int i = 0; i < SNAP_MAX; i++) {
        g_snap[i].tex = nil; g_snap[i].old = nil; g_snap[i].gen = nil; g_snap[i].gen_old = nil;
        for (int l = 0; l < FGW_LEVELS; l++) { g_snap[i].pyr[l] = nil; g_snap[i].pyr_old[l] = nil; }
        g_snap[i].serial = 0; g_snap[i].gen_serial = 0; g_snap[i].seq = 0; g_snap[i].gen_ok = 0;
        g_snap_alloc[i] = nil; g_snap_cb[i] = nil;
    }
    g_fg_mode = -1;
    g_fg_heap = nil; g_fg_tsbuf = nil; g_fg_gpu_last = 0; g_fg_seq = 0; g_fg_warm = 0; g_fg_made = 0; g_fg_resets = 0;
    g_fg_scale_pso = nil; g_fg_scale_fmt = 0; g_fg_scale_args = nil; g_fg_scale_samp = nil;
    for (int i = 0; i < SNAP_MAX; i++) { g_fg_uv[i] = nil; g_fgw_params[i] = nil; }
    for (int i = 0; i < 8; i++) g_fgw_ps[i] = nil;
    g_fgw_args = nil; g_fgw_ok = -1;
    memset(g_fgw_key, 0, sizeof g_fgw_key); memset(g_fgw_lw, 0, sizeof g_fgw_lw); memset(g_fgw_lh, 0, sizeof g_fgw_lh);
    for (int l = 0; l < FGW_LEVELS; l++) g_fgw_mv[l] = nil;
    g_fgw_mvf = nil; g_fgw_conf = nil; g_fgw_mvp = nil; g_fgw_msel = nil;
    if (g_snap_res && g_q4) [g_q4 removeResidencySet:g_snap_res];
    g_snap_res = nil; g_snap_ev = nil;

    defer_drain_wait();
    pthread_mutex_lock(&g_deferred_mu);
    g_deferred = nil;
    pthread_mutex_unlock(&g_deferred_mu);
    atomic_store(&g_defer_queued, 0);

    os_unfair_lock_lock(&g_rh_lk);
    for (unsigned i = 0; i < g_rh_n; i++) if (g_rh[i].heap) CFRelease(g_rh[i].heap);
    free(g_rh); g_rh = NULL; g_rh_n = g_rh_cap = 0; g_rh_bytes = 0;
    os_unfair_lock_unlock(&g_rh_lk);
    g_rh_mode = -1;
    atomic_store(&g_rh_made, 0);
    atomic_store(&g_rh_reused, 0);
    atomic_store(&g_rh_trimmed, 0);
    atomic_store(&g_rh_pressure, 0);
    atomic_store(&g_rh_tex_trim_req, 0);
    g_rh_tex_pressured = 0;
    rh_test_set(0, 0, 0, 0);

    pthread_mutex_lock(&g_res_commit_mu);
    pthread_mutex_lock(&g_res_mu);
    file_unwire(g_fwire, g_nfwire);
    g_fwire = NULL; g_nfwire = g_cfwire = 0;
    g_fwire_n = g_fwire_bytes = g_fwire_ns = 0;
    atomic_store(&g_fwire_fail, 0);
    for (size_t i = 0; i < g_res_qn; i++) if (g_res_q[i].o) CFRelease(g_res_q[i].o);
    free(g_res_q); g_res_q = NULL; g_res_qn = g_res_qcap = 0;
    if (g_res && g_q4) [g_q4 removeResidencySet:g_res];
    g_res_objects = nil;
    g_res_last_use = nil;
    g_res = nil;
    pthread_mutex_unlock(&g_res_mu);
    pthread_mutex_unlock(&g_res_commit_mu);

    atomic_store(&g_mp_want, 0);
    atomic_store(&g_mp_cur, 0);
    for (int i = 0; i < 3; i++) atomic_store(&g_mp_n[i], 0);
    atomic_store(&g_mp_trims, 0); atomic_store(&g_mp_freed, 0);
    g_mp_act_lv = -1;
    ks_reset();
    g_ks_seq_cur = 0; g_ks_frame = 0; g_ks_pass = 0;
    memset(g_ks_samp, 0, sizeof g_ks_samp);
    atomic_store(&g_warm_capped, 0); atomic_store(&g_warm_budget_stop, 0);
    atomic_store(&g_warm_budget_active, 0); atomic_store(&g_warm_avail_floor, 0); atomic_store(&g_warm_mp0, 0);
    atomic_store(&g_lib_copy_mode, -1); atomic_store(&g_progpf_on, -1);
    g_spare_pkgs = nil; g_spare_last = 0;
    atomic_store(&g_spare_trimmed, 0); atomic_store(&g_spare_trimmed_bytes, 0); atomic_store(&g_spare_held, 0);
    g_spare_idle_ns = 3000000000ull;
    atomic_store(&g_evict_n, 0); atomic_store(&g_evict_bytes, 0);
    memset(g_evict_why, 0, sizeof g_evict_why);
    g_sweep_on = -1; g_sweep_last = 0;
    atomic_store(&g_sweep_n, 0); atomic_store(&g_sweep_bytes, 0);
    g_dbnd_mode = -1; g_dbnd_hw = -1; g_dbnd_test_enc = NULL;
    g_dbnd_ops = g_dbnd_draws = g_dbnd_calls = g_dbnd_empty = 0;
    memset(&g_ed, 0, sizeof g_ed);
    atomic_store(&g_seg_inflight, 0);
    atomic_store(&g_slow_res_commits, 0); atomic_store(&g_slow_queue_commits, 0);
    atomic_store(&g_link_presenting, 0); atomic_store(&g_present_suspended, 0); atomic_store(&g_present_discard, 0);
    g_present_link_env = 0;
    atomic_store(&g_fstep_fine, 0);
    g_link_applied = 0; g_link_vrr_was = 0; g_link_gvrr_was = 0; g_link_hz_was = 0; g_link_waited = 0;
    g_link_waiter = 0; g_link_latched = 0; g_link_latch_out = 0; g_link_latch_exits = 0;
    g_link_latch_misses = 0; g_link_waiter_end = 0; g_link_latch_late_gpu = 0; g_link_latch_health = (nvn_link_latch_health){0};
    g_present_gpu_s = 0; atomic_store(&g_covered, 0);
    g_link_started_tick = 0;
    g_sdw_mode = -1; g_sdw_silent = 0; g_sdw_silent_seen = 0;
    g_link_probe_pending = 0; g_link_probe_at = g_link_probe_fail = 0;
    atomic_store(&g_test_link_hold, 0);
    pthread_mutex_lock(&g_present_history.mutex);
    memset(g_present_history.presented, 0, sizeof g_present_history.presented);
    memset(g_present_history.link, 0, sizeof g_present_history.link);
    pthread_mutex_unlock(&g_present_history.mutex);
    g_present_readbacks = nil;

    g_ft_valid = 0; memset(g_ft_addr, 0, sizeof g_ft_addr);
    g_vt_valid = 0; memset(g_vt_addr, 0, sizeof g_vt_addr);
    g_warm_started = 0;
    atomic_store(&g_warm_bg, 0); atomic_store(&g_warm_stop, 0); atomic_store(&g_warm_ready, 0); atomic_store(&g_warm_running, 0); atomic_store(&g_warm_done, 0);
    atomic_store(&g_sweep_warm, 0); atomic_store(&g_sweep_pairs, 0);
    atomic_store(&g_ep_t0, 0); g_warm_flush_ms = -1; atomic_store(&g_warm_flushes, 0);
    g_arch_use = nil; g_arch_cap = 0; atomic_store(&g_arch_cap_off, 0);
    atomic_store(&g_arch_sched, 0); atomic_store(&g_arch_new, 0); atomic_store(&g_arch_new_vd, 0);
    g_arch_seq = 0; g_prewarm_open = nil; g_prewarm_files = 0;
    atomic_store(&g_pre_running, 0); atomic_store(&g_pre_flushing, 0); atomic_store(&g_pre_next, 0); atomic_store(&g_pre_done, 0);
    atomic_store(&g_pre_built, 0); atomic_store(&g_pre_archived, 0); atomic_store(&g_pre_skipped, 0); atomic_store(&g_pre_failed, 0);
    g_bc_cpu = 0; g_bc_gpu = 1; g_no_bc_cache = -1; g_astc_mode_cache = -1; g_keep_on_cache = -1; g_bcp_on_cache = -1; nvn_bc_set_bc6h_rgb9e5(0);
    memset(g_za, 0, sizeof g_za); g_za_key = "none"; g_za_n = 0; g_za_total = 0; g_za_sh = NULL;
    g_line_fence = 0; g_line_end = 0; g_sub_serial = 0;
    g_sub_ready = 0; g_sub_drain = -1; g_fb_mode = -1;
    for (int i = 0; i < 8; i++) g_fbc[i] = (fb_cache_t){0};
    g_fbc_use = 0; g_fb_bar = 0; g_fb_reuse = 0; g_fb_split = 0; g_fb_split_pool = 0;
    g_fb_pass = UINT64_MAX; g_fb_wmask = g_fb_rmask = g_fb_dread = g_fb_dwrote = 0; g_fb_dread_pool = 0;
    for (int i = 0; i < 8; i++) { g_bcrt[i] = (bcrt_t){0}; g_bcrt_sh[i] = nil; g_bcrt_buf[i] = nil; }
    g_nbcrt = 0;
    g_fill_pat = nil; g_fill_pat_v = 0; g_fill_pat_ok = 0;
    g_copy_t2t_pso = nil; g_copy_t2t_vf = nil; g_copy_t2t_ff = nil; g_copy_t2t_fq = nil; g_copy_t2t_fd = nil; g_copy_t2t_fds = nil;
    g_copy_t2t_samp[0] = nil; g_copy_t2t_samp[1] = nil; g_copy_t2t_at = nil; g_copy_t2t_dss = nil; g_copy_t2t_dss_s = nil; g_copy_t2t_failed = 0;
    g_draw_tex_pso = nil; g_draw_tex_vf = nil; g_draw_tex_ff = nil; g_draw_tex_at = nil; g_draw_tex_failed = 0;
    memset(g_gcp_prev, 0, sizeof g_gcp_prev);
    os_unfair_lock_lock(&g_pso4_lk); if (g_arch_lock_fd >= 0) { close(g_arch_lock_fd); g_arch_lock_fd = -1; } g_pso4_done = 0; os_unfair_lock_unlock(&g_pso4_lk);
    os_unfair_lock_lock(&g_arch_retire_lk); g_arch_retire_dir = nil; g_arch_retire_init = 0; os_unfair_lock_unlock(&g_arch_retire_lk);
    g_vt = nil; g_ft = nil; g_ct = nil; g_up_ct = nil; g_ot = nil; g_present_args = nil;
    g_cb = nil; g_enc = nil; g_enc_pso = nil; g_enc_dss = nil; g_blit = nil; g_up_cb = nil; g_up_ce = nil;
    memset(&g_pass, 0, sizeof g_pass);
    g_commit_blocks = nil; g_prefetched_drawable = nil;
    g_ts_heap = nil; g_ts_pend = -1; g_ts_state = 0; g_ts_next = 0; g_ts_s0 = 0; g_ts_begin = 0;
    g_gp_n = 0; g_gp_state = 0; g_gp_cur = -1; g_gp_f0 = -2; g_gp_f1 = 0; g_gp_every = 0; g_gp_frame = 0; g_gp_e = NULL;
    g_pso_fsfn = nil; g_pso_lmap = NULL; g_pso_fz = (pso_fz_desc){0};
    g_ev = nil; g_ext_ev = nil;
    g_read_ev = nil; g_read_v = 0;
    g_mdi_waits = 0; g_mdi_epoch = ~0ull; g_mdi_sub = 0; g_mdi_addr = 0; g_mdi_count = 0;   // the indirect-count multi-draw's last count (mdi_count)
    for (int i = 0; i < DLSS_KEEP; i++) { g_dlss[i].sc = nil; g_dlss[i] = (dlss_scaler){0}; }
    g_dlss_use = 0;
    pthread_mutex_lock(&g_dlss_retire_mu);
    free(g_dlss_retire); g_dlss_retire = NULL; g_dlss_retire_n = g_dlss_retire_cap = 0;
    atomic_store(&g_dlss_retire_pending, 0);
    pthread_mutex_unlock(&g_dlss_retire_mu);
    g_dlss_alpha_at = nil; g_dlss_alpha_samp = nil; g_dlss_alpha_cache = nil; g_dlss_alpha_vf = nil; g_dlss_alpha_ff = nil; g_dlss_alpha_failed = 0;
    for (int i = 0; i < STAND_HEAPS; i++) g_stand_heap[i] = nil;
    g_nstand_heap = 0; g_stand_heap_at = 0;
    for (int i = 0; i < 4; i++) { g_fb_src[i] = nil; g_fb_use[i] = nil; g_fb_rid[i] = 0; }
    g_fb_n = 0; g_fb_seq = 0; g_fb_rebind = 0; g_fb_tseq = 0; g_fb_tfn = nil;
    memset(g_fb_tlmap, 0, sizeof g_fb_tlmap);
    g_fb_tdesc = (pso_fz_desc){0};
    memset(g_fb_el, 0, sizeof g_fb_el);
    g_fbsc = (typeof(g_fbsc)){0};
    for (int i = 0; i < 8; i++) { g_ms_att[i] = nil; g_ts_att[i] = nil; }
    g_ms_na = 0; g_ts_na = 0;
    g_td_list = nil; g_td_frame = -2; g_td_path = NULL; g_td_done = 0;
    g_td_layers = g_td_lcount = 0; g_td_lframe = -1; g_td_w = g_td_h = 0;
    pthread_mutex_lock(&g_present_pso_mu);
    g_present_pso = nil; g_present_pso_made = 0; g_blit_samp = nil;
    pthread_mutex_unlock(&g_present_pso_mu);
    g_fsp_plan = (typeof(g_fsp_plan)){0};
    g_fsp_pass = 0; g_fsp_n = 0; g_fsp_npass = 0; g_fsp_nwait = 0;
    g_fsm_np = 0; g_fsm_na = 0; g_fsp_phys = 0;
    memset(g_fsp_layer, 0, sizeof g_fsp_layer);
    memset(&g_fsp_last_key, 0, sizeof g_fsp_last_key);
    g_fsp_last_n = 0;
    for (int i = 0; i < 8; i++) { g_fsp_ps[i] = nil; g_fsp_last_ps[i] = nil; g_fsp_map[i] = nil; }
    for (int k = 0; k <= FSM_MAX; k++) for (int i = 0; i < 8; i++) g_fsm_map[k][i] = nil;
    g_draw_cur_ps = nil; g_draw_cur_pr = nil; g_draw_cur_ps_pass = 0;
    g_draw_cur_pso_flags = 0; g_draw_cur_vbuf_bias = 0; g_draw_cur_pull = 0;
    g_draw_mp_pr = nil; g_draw_mp_fn = NULL; g_draw_mp_ps = NULL; g_draw_mp_pass = 0; g_draw_mp_gen = 0; g_draw_mp_flags = 0;
    g_draw_cur_ds = nil; g_draw_cur_ds_pass = 0;
    g_pre_out = nil;
    g_gml_writebacks = nil; g_up_keys = nil;
    g_sp16_heaps = nil; free(g_sp16_free); g_sp16_free = NULL; g_sp16_nfree = g_sp16_freecap = 0;
    free(g_sp16_late); g_sp16_late = NULL; g_sp16_nlate = g_sp16_latecap = 0; g_sp16_live = g_sp16_peak = 0;
    g_gb_pool = nil; g_gb_sub = nil; g_gb_cur = nil; g_gb_made = 0; atomic_store(&g_gb_live_bytes, 0);
    os_unfair_lock_lock(&g_pkg_lock); g_pkg_items = nil; os_unfair_lock_unlock(&g_pkg_lock);
    atomic_store(&g_pkg_unkeyed_lost, 0);
    free(g_ipool_img_ids); g_ipool_img_ids = NULL; g_ipool_img_nids = g_ipool_img_cap = 0; g_ipool_img_rg = 0;
    free(g_ipool_img_in); g_ipool_img_in = NULL; g_ipool_img_incap = 0;
    for (int i = 0; i < FB_POOL_TABLES; i++) { g_fb_pool_table[i].buf = nil; g_fb_pool_table[i].dtt = g_fb_pool_table[i].dpf = 0; }
    g_fb_pool_snapshot = nil; g_fb_pool_root = nil; g_fb_pool_views = nil;
    g_fb_pool_nt = 0; g_fb_pool_seq = 0; g_fb_pool_ser = g_fb_pool_bar = g_fb_pool_sub = g_fb_pool_reg = g_fb_pool_storage = g_fb_pool_gen = 0;
    g_fb_pool_dw_seq = 1; g_fb_pool_snap_dw_seq = 0;
    g_fb_pool_base = g_fb_pool_copied = 0;
    memset(g_bdc, 0, sizeof g_bdc); memset(g_cbm, 0, sizeof g_cbm); memset(g_cbsc, 0, sizeof g_cbsc);
    g_present_hold = nil; atomic_store(&g_present_hold_v, 0);
    atomic_store(&g_hdr_req, -1); atomic_store(&g_hdr_game_native, -1); atomic_store(&g_hdr_vi_on, 0);
    pthread_mutex_lock(&g_hdr_mu);
    g_edr_pot = g_edr_live = 0; g_edr_pushed = 0; g_hdr_cap = -1; g_hdr_cap_raw = 0; g_hdr_cap_since = 0; g_hdr_s = 0; g_hdr_s_at = 0;
    pthread_mutex_unlock(&g_hdr_mu);
    state_reset();
    g_state_inited = 0;
    memset(&R, 0, sizeof R);
    g_pq_used_q4 = 1;
    g_q4 = nil; g_q = nil; g_dev = nil;
    g_feedback_q = nil;
    nvn_mip_skip_teardown();
}
    atomic_fetch_add(&g_defer_gen, 1);
    atomic_store(&g_image_heap_n, 0);
    atomic_store(&g_image_heap_comp_n, 0);
    atomic_store(&g_big_n, 0);
    atomic_store(&g_pair_n, 0);
    atomic_store(&g_gfx_teardown, 0);
}
