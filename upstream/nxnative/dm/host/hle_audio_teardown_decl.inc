static _Atomic int g_audio_stopping __attribute__((section("__DATA,__dm_keep")));
static dispatch_queue_t route_queue_get(void);
static void route_check(void *unused);
static void route_queue(void);
