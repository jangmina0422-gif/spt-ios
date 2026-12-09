struct thr;
uint64_t guest_gate_top_self(void);
__attribute__((noreturn)) static void teardown_exit_locked(struct thr *t);
__attribute__((noreturn)) static void teardown_from_sig(void);
int dm_teardown_is_parking(void);
void dm_teardown_check_current_thread(void);
