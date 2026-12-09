static dispatch_queue_t g_route_q __attribute__((section("__DATA,__dm_keep")));
static dispatch_once_t g_route_q_once __attribute__((section("__DATA,__dm_keep")));
static void route_q_init(void *unused) {
    (void)unused;
    g_route_q = dispatch_queue_create("dm.audio.route", DISPATCH_QUEUE_SERIAL);
}
static dispatch_queue_t route_queue_get(void) {
    dispatch_once_f(&g_route_q_once, NULL, route_q_init);
    return g_route_q;
}
static void route_drain_noop(void *unused) { (void)unused; }
static void route_check(void *unused) {
    (void)unused;
    atomic_store_explicit(&g_route_queued, 0, memory_order_release);
    if (atomic_load_explicit(&g_audio_stopping, memory_order_acquire)) return;
    audio_route_check(0);
}
static void route_queue(void) {
    if (atomic_load_explicit(&g_audio_stopping, memory_order_acquire)) return;
    if (!atomic_exchange_explicit(&g_route_queued, 1, memory_order_acq_rel))
        dispatch_async_f(route_queue_get(), NULL, route_check);
}

void dm_audio_stop_all(void) {
    aout *stopped[AOMAX] = {0};
    ain *stopped_in[AOMAX] = {0};
    ostream *stopped_os[AOMAX] = {0};
    pthread_t wd_th; int join_wd = 0;
    atomic_store_explicit(&g_audio_stopping, 1, memory_order_release);
    atomic_store(&g_io_buffer_hint_frames, 0);
    pthread_mutex_lock(&g_aos_lock);
    if (g_wd_on) {
        wd_th = g_wd_th; g_wd_on = 0; g_wd_stop = 1; join_wd = 1;
        pthread_cond_broadcast(&g_aos_cv);
    } else if (!g_wd_stop) {
        g_suspended = 0;
    }
    g_paused = 0;
    for (int i = 0; i < AOMAX; i++) {
        aout *a = g_aos[i]; if (!a) continue;
        g_aos[i] = NULL;
        if (a->guest_key) { objmap_del(a->guest_key); a->guest_key = NULL; }
        atomic_store_explicit(&a->state, STATE_STOPPED, memory_order_release);
        au_halt(a);
        if (a->backend == BK_NULL) null_stop(a);
        if (a->rel_sem) dispatch_semaphore_signal(a->rel_sem);
        stopped[i] = a;
    }
    for (int i = 0; i < AOMAX; i++) { stopped_in[i] = g_ains[i]; g_ains[i] = NULL; }
    pthread_mutex_unlock(&g_aos_lock);
    dispatch_sync_f(route_queue_get(), NULL, route_drain_noop);
    atomic_store_explicit(&g_route_queued, 0, memory_order_release);
    if (join_wd) {
        pthread_join(wd_th, NULL);
        pthread_mutex_lock(&g_aos_lock);
        g_wd_stop = 0;
        g_suspended = 0;
        pthread_mutex_unlock(&g_aos_lock);
    }
    for (int i = 0; i < AOMAX; i++) if (stopped[i]) {
        aout *a = stopped[i];
        if (a->notify_sem) {
            atomic_store_explicit(&a->notify_run, 0, memory_order_release);
            dispatch_semaphore_signal(a->notify_sem);
            pthread_join(a->notify_th, NULL);
        }
        pthread_mutex_lock(&g_aos_lock);
        int in_flight = a->start_phase == AU_CANCELED || a->start_phase == AU_STOPPING;
        a->closed = in_flight; a->reset_pending = 0;
        pthread_mutex_unlock(&g_aos_lock);
        if (!in_flight) aout_free(a);
    }
    pthread_mutex_lock(&g_os_lock);
    for (int i = 0; i < AOMAX; i++) if (g_oss[i] && !g_oss[i]->closing) {
        ostream *o = g_oss[i]; g_oss[i] = NULL; o->closing = 1;
        if (o->guest_key) { objmap_del(o->guest_key); o->guest_key = NULL; }
        stopped_os[i] = o;
    }
    pthread_mutex_unlock(&g_os_lock);
    for (int i = 0; i < AOMAX; i++) if (stopped_os[i]) ostream_release(stopped_os[i]);
    for (int i = 0; i < AOMAX; i++) if (stopped_in[i]) {
        ain *a = stopped_in[i];
        pthread_mutex_lock(&a->m);
        atomic_store_explicit(&a->state, STATE_STOPPED, memory_order_release);
        pthread_mutex_unlock(&a->m);
        dm_audio_input_stop(a->stream);
        dm_audio_input_set_notify(a->stream, NULL, NULL);
        atomic_store_explicit(&a->run, 0, memory_order_release);
        ain_wake(a);
        pthread_join(a->th, NULL);
        dm_audio_input_close(a->stream);
        dispatch_release(a->wake_sem);
        pthread_mutex_destroy(&a->m);
        free(a);
    }
    dm_audio_input_teardown();
    dispatch_sync_f(route_queue_get(), NULL, route_drain_noop);
    atomic_store_explicit(&g_route_queued, 0, memory_order_release);
    atomic_store_explicit(&g_audio_muted, 0, memory_order_release);
    atomic_store_explicit(&g_audio_stopping, 0, memory_order_release);
}
