__attribute__((noreturn)) static void teardown_exit_locked(thr_t *t) {
    wait_unlink(t);
    t->wkind = 0;
    t->paused = 1;
    t->exited = 1;
    atomic_store(&t->svc_regs, NULL);
    pthread_cond_broadcast(&t->pcv);
    pthread_setspecific(g_keythr, NULL);
    g_unlock();
    pthread_exit(NULL);
}
int dm_teardown_is_parking(void) {
    return atomic_load(&g_teardown_park);
}
void dm_teardown_check_current_thread(void) {
    if (!atomic_load(&g_teardown_park)) return;
    thr_t *t = pthread_getspecific(g_keythr);
    if (!t) return;
    g_lock();
    teardown_exit_locked(t);
}
int dm_teardown_is_guest_thread(void) {
    return pthread_getspecific(g_keythr) != NULL;
}
void dm_teardown_park_self(void) {
    while (pthread_getspecific(g_keythr)) {
        dm_teardown_check_current_thread();
        struct timespec ts = { 0, 1000000 };
        nanosleep(&ts, NULL);
    }
}

uint64_t guest_gate_top_self(void);
__attribute__((noreturn)) static void teardown_from_sig(void) {
    thr_t *t = pthread_getspecific(g_keythr);
    g_lock();
    if (t) teardown_exit_locked(t);
    g_unlock();
    pthread_exit(NULL);
}

__attribute__((weak)) void dm_guest_clock_wake_teardown(void) {}
void dm_oe_wake_teardown(void);
__attribute__((weak)) void dm_gfx_wake_teardown(void) {}
__attribute__((weak)) void dm_net_wake_teardown(void) {}
__attribute__((weak)) void dm_web_wake_teardown(void) {}

void dm_threads_park_all(void) {
    thr_t *me = pthread_getspecific(g_keythr);
    atomic_store(&g_teardown_park, 1);
    dm_guest_clock_wake_teardown();
    dm_oe_wake_teardown();
    dm_gfx_wake_teardown();
    dm_net_wake_teardown();
    dm_web_wake_teardown();
    g_lock();
    for (thr_t *t = g_all; t; t = t->all) {
        if (t == me || t->exited) continue;
        atomic_store(&t->pause_req, 1);
        atomic_fetch_or(&t->svc_state, 2);
        pthread_cond_signal(&t->cv);
        pthread_cond_broadcast(&t->pcv);
    }
    for (int round = 0; round < 500; round++) {
        if (round > 0 && (round == 5 || round == 25 || round == 100 || round == 250)) {
            g_unlock();
            dm_gfx_wake_teardown();
            g_lock();
        }
        thr_t *wait_on = NULL;
        for (thr_t *t = g_all; t; t = t->all) {
            if (t == me || t->exited || t->paused) continue;
            if (round >= 50 && t->started && t->mport && !atomic_load(&t->svc_regs) && thread_suspend(t->mport) == KERN_SUCCESS) {
                arm_thread_state64_t st; mach_msg_type_number_t c = ARM_THREAD_STATE64_COUNT;
                if (thread_get_state(t->mport, ARM_THREAD_STATE64, (thread_state_t)&st, &c) == KERN_SUCCESS &&
                    !atomic_load(&t->svc_regs) && module_of((void *)__darwin_arm_thread_state64_get_pc(st))) {
                    t->paused = 1;
                    continue;
                }
                thread_resume(t->mport);
            }
            if (!wait_on) wait_on = t;
            pthread_cond_signal(&t->cv);
            if (t->pt) pthread_kill(t->pt, SIGUSR2);
        }
        if (!wait_on) break;
        struct timespec dl; clock_gettime(CLOCK_REALTIME, &dl);
        dl.tv_nsec += 1000000; if (dl.tv_nsec >= 1000000000) { dl.tv_sec++; dl.tv_nsec -= 1000000000; }
        g_cond_wait(&wait_on->pcv, &dl);
    }
    g_unlock();
    for (int wait_k = 0; wait_k < 50; wait_k++) {
        int alive = 0;
        g_lock();
        for (thr_t *t = g_all; t; t = t->all) {
            if (t == me || !t->exited || !t->mport) continue;
            thread_basic_info_data_t bi; mach_msg_type_number_t c = THREAD_BASIC_INFO_COUNT;
            if (thread_info(t->mport, THREAD_BASIC_INFO, (thread_info_t)&bi, &c) == KERN_SUCCESS) {
                alive = 1;
                break;
            }
        }
        g_unlock();
        if (!alive) break;
        usleep(1000);
    }
    g_lock();
    if (!me) {
        for (int i = 1; i < MAX_H; i++) {
            if (g_h[i].type == O_EVENT_R || g_h[i].type == O_EVENT_W) {
                event_t *e = g_h[i].obj;
                if (e && --e->refs == 0) free(e);
            } else if (g_h[i].type == O_TRANSFER_MEMORY) {
                free(g_h[i].obj);
            }
            g_h[i].type = O_FREE;
            g_h[i].obj = NULL;
        }
        pthread_mutex_lock(&g_se_lock);
        g_nse = 0;
        pthread_mutex_unlock(&g_se_lock);
    }
    for (thr_t *t = g_all, *next = NULL; t; t = next) {
        next = t->all;
        if (t != me && t->exited) {
            for (int i = 1; i < MAX_H; i++) {
                if (g_h[i].type == O_THREAD && g_h[i].obj == t) {
                    g_h[i].type = O_FREE;
                    g_h[i].obj = NULL;
                }
            }
            thr_free(t);
        }
    }
    if (!me) {
        g_wait = NULL;
        g_wake_unlocked = 1;
        atomic_store(&g_teardown_park, 0);
    }
    g_unlock();
}
