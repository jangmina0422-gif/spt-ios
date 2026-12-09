// Adaptive iOS render-target heap recycle and joint memory-pressure convergence helpers (nvn_mtl.m).
#ifdef RH_RECYCLE_DECL

static int g_rh_mode = -1;
static _Atomic int g_rh_pressure;
static _Atomic int g_rh_tex_trim_req;   // pending texture-cache trim tier (1 = warn, 2 = critical), consumed in mtl_sub_begin
static int g_rh_tex_pressured;          // ghost table is currently capped at RH_MEM_GHOST_CAP under memory pressure
enum { RH_MEM_GHOST_CAP = 64 };
static _Atomic int g_rh_test_override, g_rh_test_is_ios, g_rh_test_pressure;
static _Atomic uint64_t g_rh_test_avail_bytes;
static void rh_mem_pressure_request(int tier) __attribute__((unused));
static void rh_mem_trim_sub_begin(void);
static void rh_test_set(int enable, int is_ios, uint64_t avail_bytes, int pressure);
static void rh_cur_policy(rh_policy *out);
static uint64_t rh_evict_to_budget(uint64_t now, const rh_policy *p, unsigned *n_out);

#else

static void rh_mem_pressure_request(int tier) {
    if (tier <= 0) return;
    int cur = atomic_load_explicit(&g_rh_tex_trim_req, memory_order_relaxed);
    while (tier > cur && !atomic_compare_exchange_weak_explicit(&g_rh_tex_trim_req, &cur, tier, memory_order_release, memory_order_relaxed)) {}
}

static void rh_test_set(int enable, int is_ios, uint64_t avail_bytes, int pressure) {
    atomic_store_explicit(&g_rh_test_is_ios, is_ios, memory_order_relaxed);
    atomic_store_explicit(&g_rh_test_avail_bytes, avail_bytes, memory_order_relaxed);
    atomic_store_explicit(&g_rh_test_pressure, pressure, memory_order_relaxed);
    atomic_store_explicit(&g_rh_test_override, enable, memory_order_release);
}

static void rh_cur_policy(rh_policy *out) {
    int is_ios = TARGET_OS_IPHONE;
    uint64_t avail = 0;
    int pressure = atomic_load_explicit(&g_rh_pressure, memory_order_relaxed);
#if TARGET_OS_IPHONE
    avail = (uint64_t)os_proc_available_memory();
#endif
    if (atomic_load_explicit(&g_rh_test_override, memory_order_acquire)) {
        is_ios = atomic_load_explicit(&g_rh_test_is_ios, memory_order_relaxed);
        avail = atomic_load_explicit(&g_rh_test_avail_bytes, memory_order_relaxed);
        pressure = atomic_load_explicit(&g_rh_test_pressure, memory_order_relaxed);
    }
    *out = rh_policy_for_platform(is_ios, avail, pressure);
}

// Evict expired or over-budget entries in 64-entry batches, releasing and calling res_remove outside g_rh_lk. -> bytes freed
static uint64_t rh_evict_to_budget(uint64_t now, const rh_policy *p, unsigned *n_out) {
    uint64_t bytes = 0;
    unsigned total = 0;
    if (!p) { if (n_out) *n_out = 0; return 0; }
    for (;;) {
        void *drop[64];
        unsigned nd = 0;
        os_unfair_lock_lock(&g_rh_lk);
        while (g_rh_n && nd < 64) {
            unsigned old = 0;
            for (unsigned i = 1; i < g_rh_n; i++) {
                if (g_rh[i].t < g_rh[old].t) old = i;
            }
            if (!rh_needs_evict(g_rh_bytes, now, g_rh[old].t, p)) break;
            drop[nd++] = g_rh[old].heap;
            bytes += g_rh[old].size;
            g_rh_bytes = g_rh_bytes >= g_rh[old].size ? g_rh_bytes - g_rh[old].size : 0;
            g_rh[old] = g_rh[--g_rh_n];
        }
        int more = g_rh_n != 0 && nd == 64;
        os_unfair_lock_unlock(&g_rh_lk);
        if (!nd) break;
        for (unsigned i = 0; i < nd; i++) {
            id<MTLHeap> h = CFBridgingRelease(drop[i]);
            res_remove(h);
        }
        total += nd;
        atomic_fetch_add(&g_rh_trimmed, nd);
        if (!more) break;
    }
    if (n_out) *n_out = total;
    return bytes;
}

// Joint memory-pressure trim on the submit thread (mtl_sub_begin, before a command buffer opens): converges RT heaps together with idle
// texture ghost entries (down to RH_MEM_GHOST_CAP while sparing in-use entries), packaged texture spare copies, view cache, idle unreferenced
// shared textures, idle upload staging slot blocks, and malloc pages. Driven by the single g_mp_src memory-pressure source (never a second listener).
static void rh_mem_trim_sub_begin(void) { @autoreleasepool {
    if (atomic_load(&g_gfx_teardown)) return;
    int tier = atomic_exchange_explicit(&g_rh_tex_trim_req, 0, memory_order_acq_rel);
    if (!tier) {
        if (g_rh_tex_pressured && !atomic_load_explicit(&g_rh_pressure, memory_order_acquire)) {
            pthread_mutex_lock(&g_smu);
            own_ghost_limit_set_locked(NGHOST);
            pthread_mutex_unlock(&g_smu);
            g_rh_tex_pressured = 0;
        }
        return;
    }
    rh_trim();
    int still_pressured = atomic_load_explicit(&g_rh_pressure, memory_order_acquire) != 0;
    __block unsigned gn = 0, spn = 0;
    __block uint64_t spb = 0;
    uint32_t orn = 0; uint64_t orb = 0;
    NSMutableArray *spares = [NSMutableArray array];
    pthread_mutex_lock(&g_smu);
    own_ghost_limit_set_locked(RH_MEM_GHOST_CAP);
    gn = own_ghost_enforce_locked(NULL);
    if (!still_pressured) own_ghost_limit_set_locked(NGHOST);
    own_each_locked(^(uint64_t serial, id ob, int ghost) {
        (void)serial;
        if (ghost || ![ob isKindOfClass:NvPkg.class]) return;
        NvPkg *pk = ob;
        if (pk->spare) {
            spb += pk->spare.heap ? 0 : pk->spare.allocatedSize;
            spn++;
            [spares addObject:pk->spare];
            pk->spare = nil;
        }
    });
    orn = own_alias_evict_idle_locked(tier >= 2 ? 16 : 64, &orb);
    pthread_mutex_unlock(&g_smu);
    for (id sp in spares) defer_obj_release(sp);
    [spares removeAllObjects];
    spares = nil;
    unsigned ovn = 0;
    os_unfair_lock_lock(&g_rmu);
    ovn = g_vc.n;
    nvn_hm_clear(&g_vc, vc_set_free);
    os_unfair_lock_unlock(&g_rmu);
    unsigned blk_n = 0; uint64_t blkb = 0;
    int dropped_res = 0;
    if (!g_up_cb && !g_up_block) {
        for (unsigned s = 0; s < 3; s++) {
            int busy = atomic_load(&g_up_alloc_busy[s]);
            if (!busy) {
                if (g_up_slot_blk[s]) { blkb += g_up_slot_blk[s].length; blk_n++; up_idle_drop(&g_up_slot_blk[s]); dropped_res = 1; }
                if (g_up_slot_over[s]) { blkb += g_up_slot_over[s].length; blk_n++; up_idle_drop(&g_up_slot_over[s]); dropped_res = 1; }
                g_up_slot_want[s] = 0;
                g_up_idle_slot[s] = (up_idle_slot){0};
            } else if (tier >= 2) {
                if (g_up_slot_blk[s]) { blkb += g_up_slot_blk[s].length; blk_n++; id b = g_up_slot_blk[s]; g_up_slot_blk[s] = nil; defer_obj_release(b); }
                if (g_up_slot_over[s]) { blkb += g_up_slot_over[s].length; blk_n++; id b = g_up_slot_over[s]; g_up_slot_over[s] = nil; defer_obj_release(b); }
                g_up_slot_want[s] = 0;
                g_up_idle_slot[s] = (up_idle_slot){0};
            }
        }
    }
    if (g_dev && g_q4 && !g_up_cb && (tier >= 2 || gn || spn || orn || blk_n)) {
        mtl_finish_gpu();
        pthread_mutex_lock(&g_deferred_mu);
        for (NvDeferredRelease *d in g_deferred) if (d->fence > g_done) d->fence = g_done;
        pthread_mutex_unlock(&g_deferred_mu);
        defer_drain();
        res_commit();
    } else if (dropped_res) {
        res_commit();
    }
    malloc_zone_pressure_relief(NULL, 0);
    g_rh_tex_pressured = still_pressured;
    MLOG("memory pressure trim (tier %d): idle ghost dropped %u (cap %d), spares %u (%llu MB), view cache %u, idle shared %u (%llu MB), staging blocks %u (%llu MB)",
         tier, gn, still_pressured ? (int)RH_MEM_GHOST_CAP : (int)NGHOST, spn, (unsigned long long)(spb >> 20), ovn, orn, (unsigned long long)(orb >> 20), blk_n, (unsigned long long)(blkb >> 20));
} }

#endif
