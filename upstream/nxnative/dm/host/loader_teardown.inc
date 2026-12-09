#ifndef DM_GATES_TEARDOWN_DEFINED
__attribute__((weak)) void dm_gates_teardown(void) {}
#endif
void dm_modules_teardown(void) {
    dm_gates_teardown();
    for (int i = 0; i < g_nmod; i++) {
        module_t *m = &g_mod[i];
        free(m->symh); m->symh = NULL;
        free(m->pristine); m->pristine = NULL;
        if (m->dir && m->dir != g_module_dir) free((void *)m->dir);
        m->dir = NULL;
        if (!m->base || !m->size) continue;
        uint64_t pre = m->patch_off < 0 ? (uint64_t)-m->patch_off : 0;
        uint8_t *start = m->base - pre;
        size_t total = (size_t)(pre + m->size);
        if (!g_jit_base || start < g_jit_base || start >= g_jit_base + g_jit_span) {
#if TARGET_OS_IPHONE
            vm_deallocate(mach_task_self(), (vm_address_t)start, total);
#else
            munmap(start, total);
#endif
        }
        m->base = NULL; m->size = 0; m->loaded = 0;
    }
    if (g_jit_base && g_jit_span) {
#if TARGET_OS_IPHONE
        vm_deallocate(mach_task_self(), (vm_address_t)g_jit_base, (vm_size_t)g_jit_span);
#else
        munmap(g_jit_base, (size_t)g_jit_span);
#endif
        g_jit_base = NULL; g_jit_span = 0;
    }
    memset(g_jit_mod, 0, sizeof g_jit_mod);
    g_njit_mod = 0;
    memset(g_refused, 0, sizeof g_refused);
    g_nrefused = 0;
    free(g_mod); g_mod = NULL;
    free(g_loaded); g_loaded = NULL;
    g_nmod = 0; g_nloaded = 0; g_mod_capacity = 0;
#if !TARGET_OS_IPHONE
    if (g_mod_span && g_mod_span_len) {
        munmap(g_mod_span, g_mod_span_len);
        g_mod_span = NULL; g_mod_span_len = 0; g_mod_span_page = 0;
    }
#endif
    g_sdk_major = -1; g_sdk_ounce = -1;
    g_nvn2_table = NULL; g_nvn2_cases = NULL; g_nvn2_last = 0; g_nvn2_found = -1;
    g_fstep_variable = 0;
#if TARGET_OS_IPHONE
    g_game_image = DM_HOST_IMAGE;
#endif
    free(g_fidx); g_fidx = NULL; g_fmask = 0;
    free(g_force_hits); g_force_hits = NULL;
    g_force = NULL; g_nforce = 0;
    g_state_page = NULL; dm_fps_state = NULL; g_fps_mod = NULL;
    dm_fps_step_max = 0; g_render_scale_max = 1.0f; g_fstep_t120 = 0; g_fps_cut_active = 0;
    g_rtld_manual_lookup = NULL;
}
