static _Atomic int g_gfx_teardown;
static os_unfair_lock g_arch_retire_lk = OS_UNFAIR_LOCK_INIT;
static NSString *g_arch_retire_dir;
static int g_arch_retire_init;
static os_unfair_lock g_pso4_lk = OS_UNFAIR_LOCK_INIT;
static int g_pso4_done;
static int g_arch_lock_fd = -1;
static __strong id<MTLBuffer> g_fill_pat;
static uint32_t g_fill_pat_v;
static int g_fill_pat_ok;
static NSMutableDictionary<NSNumber *, id<MTLRenderPipelineState>> *g_copy_t2t_pso;
static id<MTLFunction> g_copy_t2t_vf, g_copy_t2t_ff, g_copy_t2t_fq, g_copy_t2t_fd, g_copy_t2t_fds;
static id<MTLSamplerState> g_copy_t2t_samp[2];
static id<MTL4ArgumentTable> g_copy_t2t_at;
static id<MTLDepthStencilState> g_copy_t2t_dss, g_copy_t2t_dss_s;
static int g_copy_t2t_failed;
static NSMutableDictionary<NSNumber *, id<MTLRenderPipelineState>> *g_draw_tex_pso;
static id<MTLFunction> g_draw_tex_vf, g_draw_tex_ff;
static id<MTL4ArgumentTable> g_draw_tex_at;
static int g_draw_tex_failed;
static _Atomic uint64_t g_defer_gen __attribute__((section("__DATA,__dm_keep")));
static dispatch_group_t g_bg_group __attribute__((section("__DATA,__dm_keep")));
static dispatch_once_t g_bg_group_once __attribute__((section("__DATA,__dm_keep")));
static inline dispatch_group_t bg_group(void) {
    dispatch_once(&g_bg_group_once, ^{ g_bg_group = dispatch_group_create(); });
    return g_bg_group;
}
static inline void bg_async(dispatch_queue_t q, dispatch_block_t b) {
    if (atomic_load(&g_gfx_teardown)) return;
    dispatch_group_async(bg_group(), q, ^{ if (!atomic_load(&g_gfx_teardown)) b(); });
}
static id<MTLComputePipelineState> g_pair_cmp_ps[3];
static int g_pair_cmp_done;
static os_unfair_lock g_pair_cmp_lk = OS_UNFAIR_LOCK_INIT;
static void pair_cmp_init(void);
