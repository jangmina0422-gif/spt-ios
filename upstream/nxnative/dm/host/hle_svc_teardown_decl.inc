static _Atomic int g_gf_stop;
static pthread_mutex_t g_bg_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t g_bg_cv = PTHREAD_COND_INITIALIZER;
static pthread_t g_gf_th, g_aw_th, g_rf_th;
static int g_gf_th_on, g_aw_th_on, g_rf_th_on;
static int bg_sleep(unsigned sec);
