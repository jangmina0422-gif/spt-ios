// Static texture top-mip skipping (DM_NVN_TEX_MIP_SKIP=0|1|2).
// Skips the finest 1 or 2 mip levels of large block-compressed packaged 2D / 2D-array textures
// at upload time to cut GPU memory footprint and bandwidth without recompiling games.
// Textures that become GPU copy/clear sources or destinations are hardened back to full size
// (keyed by guest storage address) so terrain/atlas copies never read truncated levels.
#ifndef DM_NVN_MIP_SKIP_H
#define DM_NVN_MIP_SKIP_H

#include <os/lock.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
    uint32_t width, height, levels, samples, block_w, block_h;
    int has_layout, has_mem, is_2d, sparse_pool, linear;
} nvn_mip_skip_desc;

typedef struct {
    uint64_t *keys;
    size_t cap, count;
} nvn_mip_skip_set;

static _Atomic int g_nvn_mip_skip_env = -1;
static os_unfair_lock g_nvn_mip_skip_lk = OS_UNFAIR_LOCK_INIT;
static nvn_mip_skip_set g_nvn_mip_skip_hardened = {0};
static _Atomic uint64_t g_nvn_mip_skip_uploads = 0;
static _Atomic uint64_t g_nvn_mip_skip_hardens = 0;
static _Atomic uint64_t g_nvn_mip_skip_saved = 0;

static inline unsigned nvn_mip_skip_parse(const char *s) {
    if (!s || !*s) return 0;
    char *end = NULL;
    long v = strtol(s, &end, 10);
    if (end == s || v <= 0) return 0;
    return v >= 2 ? 2u : 1u;
}

static inline unsigned nvn_mip_skip_mode(void) {
    int v = atomic_load_explicit(&g_nvn_mip_skip_env, memory_order_relaxed);
    if (v < 0) {
        v = (int)nvn_mip_skip_parse(getenv("DM_NVN_TEX_MIP_SKIP"));
        atomic_store_explicit(&g_nvn_mip_skip_env, v, memory_order_relaxed);
    }
    return (unsigned)v;
}

static inline void nvn_mip_skip_reset_env(void) {
    atomic_store_explicit(&g_nvn_mip_skip_env, -1, memory_order_relaxed);
}

// Effective mip count that a 2D texture of width x height can hold.
static inline uint32_t nvn_mip_skip_fit_levels(uint32_t w, uint32_t h, uint32_t levels) {
    uint32_t big = w > h ? w : h;
    uint32_t fit = 1;
    while (big >> fit) fit++;
    if (!levels) levels = 1;
    return levels < fit ? levels : fit;
}

// Number of top mip levels to skip (0, 1, or 2) for a packaged texture candidate.
// Preserves at least 2 mip levels, at least 128x128 dimensions, and exact compression block alignment
// so downstream compressed uploads and BC-to-ASTC 4x4 transcoders always see aligned extents.
static inline unsigned nvn_mip_skip_calc(const nvn_mip_skip_desc *d, unsigned req_skip) {
    if (!d || !req_skip) return 0;
    if (!d->has_layout || !d->has_mem || !d->is_2d || d->sparse_pool || d->linear) return 0;
    if (d->samples > 1 || d->block_w < 2 || d->block_h < 2) return 0;
    uint32_t lo = d->width < d->height ? d->width : d->height;
    uint32_t hi = d->width < d->height ? d->height : d->width;
    if (hi < 512u || lo < 256u) return 0;
    uint32_t levels = nvn_mip_skip_fit_levels(d->width, d->height, d->levels);
    if (levels < 3u) return 0;
    unsigned max_try = req_skip > 2u ? 2u : req_skip;
    for (unsigned s = max_try; s >= 1u; s--) {
        if (levels < s + 2u) continue;
        uint32_t nw = d->width >> s;
        uint32_t nh = d->height >> s;
        if (nw < 128u || nh < 128u) continue;
        if ((nw % d->block_w) != 0u || (nh % d->block_h) != 0u) continue;
        return s;
    }
    return 0;
}

static inline uint64_t nvn_mip_skip_saved_bytes(uint64_t level_skip_offset, uint32_t layers) {
    return level_skip_offset * (uint64_t)(layers ? layers : 1u);
}

static inline size_t nvn_mip_skip_slot(uint64_t k, size_t cap) {
    return (size_t)((k * 0x9E3779B97F4A7C15ull) >> 17) & (cap - 1u);
}

static inline int nvn_mip_skip_set_has(const nvn_mip_skip_set *s, uint64_t k) {
    if (!s->cap || !k) return 0;
    for (size_t i = nvn_mip_skip_slot(k, s->cap);; i = (i + 1u) & (s->cap - 1u)) {
        if (s->keys[i] == k) return 1;
        if (!s->keys[i]) return 0;
    }
}

static inline int nvn_mip_skip_set_add(nvn_mip_skip_set *s, uint64_t k) {
    if (!k || nvn_mip_skip_set_has(s, k)) return 0;
    if ((s->count + 1u) * 2u > s->cap) {
        size_t oc = s->cap, nc = oc ? oc * 2u : 256u;
        uint64_t *o = s->keys;
        uint64_t *nk = (uint64_t *)calloc(nc, sizeof *nk);
        if (!nk) return 0;
        s->keys = nk;
        s->cap = nc;
        s->count = 0;
        for (size_t i = 0; i < oc; i++) {
            if (o[i]) {
                size_t j = nvn_mip_skip_slot(o[i], nc);
                while (nk[j]) j = (j + 1u) & (nc - 1u);
                nk[j] = o[i];
                s->count++;
            }
        }
        free(o);
    }
    size_t i = nvn_mip_skip_slot(k, s->cap);
    while (s->keys[i]) i = (i + 1u) & (s->cap - 1u);
    s->keys[i] = k;
    s->count++;
    return 1;
}

static inline void nvn_mip_skip_set_clear(nvn_mip_skip_set *s) {
    free(s->keys);
    s->keys = NULL;
    s->cap = 0;
    s->count = 0;
}

static inline int nvn_mip_skip_is_hardened(uint64_t addr) {
    if (!addr) return 0;
    os_unfair_lock_lock(&g_nvn_mip_skip_lk);
    int r = nvn_mip_skip_set_has(&g_nvn_mip_skip_hardened, addr);
    os_unfair_lock_unlock(&g_nvn_mip_skip_lk);
    return r;
}

static inline int nvn_mip_skip_mark_hardened(uint64_t addr) {
    if (!addr) return 0;
    os_unfair_lock_lock(&g_nvn_mip_skip_lk);
    int added = nvn_mip_skip_set_add(&g_nvn_mip_skip_hardened, addr);
    os_unfair_lock_unlock(&g_nvn_mip_skip_lk);
    return added;
}

static inline void nvn_mip_skip_record_upload(uint64_t saved_bytes) {
    atomic_fetch_add_explicit(&g_nvn_mip_skip_uploads, 1u, memory_order_relaxed);
    atomic_fetch_add_explicit(&g_nvn_mip_skip_saved, saved_bytes, memory_order_relaxed);
}

static inline void nvn_mip_skip_record_harden(void) {
    atomic_fetch_add_explicit(&g_nvn_mip_skip_hardens, 1u, memory_order_relaxed);
}

static inline void nvn_mip_skip_stats(uint64_t *skipped, uint64_t *hardened, uint64_t *saved_bytes) {
    if (skipped) *skipped = atomic_load_explicit(&g_nvn_mip_skip_uploads, memory_order_relaxed);
    if (hardened) *hardened = atomic_load_explicit(&g_nvn_mip_skip_hardens, memory_order_relaxed);
    if (saved_bytes) *saved_bytes = atomic_load_explicit(&g_nvn_mip_skip_saved, memory_order_relaxed);
}

static inline void nvn_mip_skip_teardown(void) {
    os_unfair_lock_lock(&g_nvn_mip_skip_lk);
    nvn_mip_skip_set_clear(&g_nvn_mip_skip_hardened);
    os_unfair_lock_unlock(&g_nvn_mip_skip_lk);
    atomic_store_explicit(&g_nvn_mip_skip_uploads, 0u, memory_order_relaxed);
    atomic_store_explicit(&g_nvn_mip_skip_hardens, 0u, memory_order_relaxed);
    atomic_store_explicit(&g_nvn_mip_skip_saved, 0u, memory_order_relaxed);
    atomic_store_explicit(&g_nvn_mip_skip_env, -1, memory_order_relaxed);
}

#endif
