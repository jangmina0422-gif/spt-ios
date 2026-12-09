void dm_gl_teardown(void) { @autoreleasepool {
    if (g_cur_key_ok) pthread_setspecific(g_cur_key, NULL);
    t_egl_error = 0x3000;
    t_egl_api = 0;
    if (!g_dev) { dm_msl_trailer_teardown(); return; }
    dm_gl_drain();
    pthread_mutex_lock(&g_gl_mu);
    t_gl_depth = 1;
    pass_end();
    g_cb = nil;
    g_cb_samplers = nil;
    pthread_mutex_lock(&g_last_mu);
    g_last_cb = nil;
    pthread_mutex_unlock(&g_last_mu);
    memset(&g_pend_clear, 0, sizeof g_pend_clear);
    memset(&t_cur, 0, sizeof t_cur);
    t_gl_depth = 0;

    while (g_contexts) {
        gl_context *c = g_contexts;
        c->destroyed = 1;
        c->owner = NULL;
        c->draw = c->read = NULL;
        context_free(c);
    }
    context_activate(&g_default_context);
    h_glUseProgram(0);
    state_release_buffers(&S);
    vao_release_buffers(&g_vao0);

    for (int i = 0; i < 64; i++) { g_arena[i].buf = nil; g_arena[i].used = 0; g_arena[i].serial = 0; }
    g_narena = 0; g_cur_arena = -1;

    for (uint32_t i = 0; i < g_ntexs; i++) if (g_texs[i]) { texture_buffer_attach(g_texs[i], NULL); tex_drop(g_texs[i]); g_texs[i]->smp = nil; free(g_texs[i]); }
    free(g_texs); g_texs = NULL; g_ntexs = g_captexs = 0;

    for (uint32_t i = 0; i < g_nbufs; i++) if (g_bufs[i]) { g_bufs[i]->mb = nil; free(g_bufs[i]); }
    free(g_bufs); g_bufs = NULL; g_nbufs = g_capbufs = 0;

    for (uint32_t i = 0; i < g_nrbs; i++) if (g_rbs[i]) { g_rbs[i]->tex = g_rbs[i]->linear_rt = nil; free(g_rbs[i]); }
    free(g_rbs); g_rbs = NULL; g_nrbs = g_caprbs = 0;

    for (uint32_t i = 0; i < g_nfbs; i++) free(g_fbs[i]);
    free(g_fbs); g_fbs = NULL; g_nfbs = g_capfbs = 0;

    for (uint32_t i = 0; i < g_nvaos; i++) if (g_vaos[i]) { vao_release_buffers(g_vaos[i]); free(g_vaos[i]); }
    free(g_vaos); g_vaos = NULL; g_nvaos = g_capvaos = 0;

    for (uint32_t i = 0; i < g_nsos; i++) free(g_sos[i]);
    free(g_sos); g_sos = NULL; g_nsos = g_capsos = 0;

    for (uint32_t i = 0; i < g_nsps; i++) if (g_sps[i]) {
        if (g_sps[i]->is_prog) prog_clear(&g_sps[i]->p);
        else { free(g_sps[i]->s.src); g_sps[i]->s.fn = nil; }
        free(g_sps[i]);
    }
    free(g_sps); g_sps = NULL; g_nsps = g_capsps = 0;

    for (int i = 0; i < g_nsamp_cache; i++) g_samp_cache[i].s = nil;
    g_nsamp_cache = 0;
    for (int i = 0; i < g_ndss_cache; i++) g_dss_cache[i].s = nil;
    g_ndss_cache = 0;
    for (int i = 0; i < g_nclr_cache; i++) g_clr_cache[i] = nil;
    g_nclr_cache = 0;

    for (int i = 0; i < NWIN; i++) { g_win.col[i] = g_win.srgb_rt[i] = nil; g_win.serial[i] = g_win.ticket[i] = 0; }
    g_win.ds = nil; g_win.made = 0; g_win.cur = 0; g_win.w = 0; g_win.h = 0;

    for (int i = 0; i < g_nsh; i++) { free(g_sh[i].a); free(g_sh[i].u); free(g_sh[i].t); free(g_sh[i].b); }
    free(g_sh); g_sh = NULL; g_nsh = 0;

    memset(g_active_query, 0, sizeof g_active_query);
    for (uint32_t i = 0; i < g_nqueries; i++) if (g_queries[i]) query_free(g_queries[i]);
    free(g_queries); g_queries = NULL; g_nqueries = g_capqueries = 0;

    prog_clear(&g_ffp); memset(&g_ffp, 0, sizeof g_ffp);
    memset(g_ffsi, 0, sizeof g_ffsi);
    memset(&F, 0, sizeof F);
    g_ff_failed = 0; g_ctx_fixed = 0; g_ctx_profile = 1; g_ctx_es = NULL;
    if (g_syncs) {
        CFSetApplyFunction(g_syncs, sync_free, NULL);
        CFRelease(g_syncs);
        g_syncs = NULL;
    }

    while (g_surfaces) {
        egl_surface *s = g_surfaces;
        g_surfaces = s->next;
        free(s);
    }
    memset(&g_egl, 0, sizeof g_egl);
    g_default_share = (gl_share){0};
    g_default_context = (gl_context){
        .state = GL_STATE_DEFAULT, .profile = 1, .share = &g_default_share,
    };
    g_loaded_context = &g_default_context;
    S = (gl_state)GL_STATE_DEFAULT;
    memset(&g_vao0, 0, sizeof g_vao0);
    g_next_surface = 3;
    g_next_handle = 2;
    g_next_swap = 0;
    g_frames = 0;
    g_renderprogs_done = 0;

#if TARGET_OS_OSX
    while (g_capture_stages) {
        capture_stage *c = g_capture_stages;
        g_capture_stages = c->next;
        sh_free(&c->info);
        c->fn = nil;
        free(c);
    }
#endif
    g_capture_dir = g_capture_compiler = NULL;
    memset(&P, 0, sizeof P); enc_reset();
    g_map_wait_ns = 10000000000ull;
    g_gl_error = 0; g_compiles = 0;

    g_lib = nil; g_util = nil; g_read_bc_pso = nil;
    dm_msl_trailer_teardown();
    g_samp0 = nil;
    g_tex0 = nil; g_cube0 = nil; g_tex3d0 = nil; g_arr0 = nil; g_uint0 = nil; g_tbuf0 = nil;
    g_ev = nil; g_q = nil; g_dev = nil;
    t_gl_depth = 0;
    pthread_mutex_unlock(&g_gl_mu);
} }
