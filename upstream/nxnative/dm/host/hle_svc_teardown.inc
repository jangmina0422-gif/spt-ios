static int bg_sleep(unsigned sec) {
    struct timespec ts; clock_gettime(CLOCK_REALTIME, &ts); ts.tv_sec += sec;
    pthread_mutex_lock(&g_bg_lock);
    while (!atomic_load(&g_gf_stop)) {
        if (pthread_cond_timedwait(&g_bg_cv, &g_bg_lock, &ts) == ETIMEDOUT) break;
    }
    int stop = atomic_load(&g_gf_stop);
    pthread_mutex_unlock(&g_bg_lock);
    return stop;
}

static _Atomic int64_t g_alias_mapped;   // bytes mapped in the alias region (page bitmap)
static void region_table_clear(void);
void dm_guest_memory_release(int unmap_as) {
    pthread_mutex_lock(&g_init_lock);
    pthread_mutex_lock(&g_map_lock);
    if (!g_as || !g_reserve) { pthread_mutex_unlock(&g_map_lock); pthread_mutex_unlock(&g_init_lock); return; }
    if (!unmap_as) {
        if (g_gf_n > 0) {
            msync(g_as, g_reserve, MS_ASYNC);
            madvise(g_as, g_reserve, MADV_DONTNEED);
        }
        pthread_mutex_unlock(&g_map_lock);
        pthread_mutex_unlock(&g_init_lock);
        return;
    }
    atomic_store_explicit(&g_mem_ready, 0, memory_order_release);
    pthread_mutex_unlock(&g_map_lock);
    pthread_mutex_lock(&g_bg_lock);
    atomic_store(&g_gf_stop, 1);
    pthread_cond_broadcast(&g_bg_cv);
    pthread_mutex_unlock(&g_bg_lock);
    if (g_gf_th_on) { pthread_join(g_gf_th, NULL); g_gf_th_on = 0; }
    if (g_aw_th_on) { pthread_join(g_aw_th, NULL); g_aw_th_on = 0; }
    if (g_rf_th_on) { pthread_join(g_rf_th, NULL); g_rf_th_on = 0; }
    pthread_mutex_lock(&g_map_lock);
    madvise(g_as, g_reserve, MADV_FREE);
    munmap(g_as, g_reserve);
    for (int i = 0; i < g_gf_n; i++) {
        if (g_gf_tab[i] >= 0) close(g_gf_tab[i]);
        g_gf_tab[i] = -1;
    }
    g_gf_n = 0;
    g_as = g_heap = g_alias = g_stack = NULL;
    g_reserve = g_heap_cur = g_heap_cap = g_heap_seen = g_alias_cap = g_stack_cap = 0;
    g_nmap = 0;
    g_shared_maps = 0;
    pthread_mutex_lock(&g_dshare_mu);
    free(g_dshare); g_dshare = NULL; g_ndshare = g_cdshare = 0;
    pthread_mutex_unlock(&g_dshare_mu);
    memset(g_stack_pending, 0, sizeof g_stack_pending);
    g_stack_pending_rr = 0;
    for (hle_transfer_mapping *m = g_transfer_mappings, *next; m; m = next) { next = m->next; *m = (hle_transfer_mapping){0}; }
    g_transfer_mappings = NULL;
    atomic_store(&g_alias_mapped, 0);
    atomic_store(&g_alias_hw, 0);
    atomic_store(&g_gf_punched, 0);
    atomic_store(&g_snowdrop_large_pages, SNOWDROP_POOL_ORIG >> 16);
    free((void *)g_alias_bits); g_alias_bits = NULL;
    free(g_alias_exposed); g_alias_exposed = NULL;
    free(g_alias_rel); g_alias_rel = NULL;
    free(g_alias_aged); g_alias_aged = NULL;
    pthread_mutex_unlock(&g_map_lock);
    pthread_mutex_unlock(&g_init_lock);
    region_table_clear();
}
