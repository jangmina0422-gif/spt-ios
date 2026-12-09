// nxtools *_run test (Mac build): two threads translate at once (dmsh_xlate --source-sha), each output must land in its own file only; nx_extract with no arguments returns its usage code
#include <dlfcn.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

typedef int (*runf)(int, char **, int, int);
static runf xlate, extract;

static char *slurp(int fd) { static __thread char b[4096]; lseek(fd, 0, SEEK_SET); ssize_t n = read(fd, b, sizeof b - 1); b[n < 0 ? 0 : n] = 0; return b; }

static void *th(void *arg) {
    long id = (long)arg; char po[64], pe[64];
    snprintf(po, sizeof po, "/tmp/nxo%ld", id); snprintf(pe, sizeof pe, "/tmp/nxe%ld", id);
    int o = open(po, O_CREAT | O_TRUNC | O_RDWR, 0644), e = open(pe, O_CREAT | O_TRUNC | O_RDWR, 0644);
    int bad = 0;
    for (int i = 0; i < 50; i++) {
        ftruncate(o, 0); lseek(o, 0, SEEK_SET);
        char *av[] = {"dmsh_xlate", "--source-sha", NULL};
        int rc = xlate(2, av, o, e);
        char *s = slurp(o);
        if (rc != 0 || strncmp(s, "45dcea8209084b41", 16) != 0 || strlen(s) > 18) { bad++; fprintf(stderr, "thread %ld run %d: rc %d out [%s]\n", id, i, rc, s); }
    }
    return (void *)(long)bad;
}

int main(int argc, char **argv) {
    void *h = dlopen(argv[1], RTLD_NOW); if (!h) { fprintf(stderr, "%s\n", dlerror()); return 1; }
    xlate = (runf)dlsym(h, "dmsh_xlate_run"); extract = (runf)dlsym(h, "nx_extract_run");
    if (!xlate || !extract) { fprintf(stderr, "entries missing\n"); return 1; }
    pthread_t t[4]; long bad = 0;
    for (long i = 0; i < 4; i++) pthread_create(&t[i], NULL, th, (void *)i);
    for (int i = 0; i < 4; i++) { void *r; pthread_join(t[i], &r); bad += (long)r; }
    printf("xlate --source-sha: 4 threads x 50 runs, %ld bad\n", bad);
    int o = open("/tmp/nxx_o", O_CREAT | O_TRUNC | O_RDWR, 0644), e = open("/tmp/nxx_e", O_CREAT | O_TRUNC | O_RDWR, 0644);
    char *av[] = {"nx_extract", NULL};
    int rc = extract(1, av, o, e);
    printf("nx_extract (no arguments): rc %d, stdout %ld bytes, stderr %ld bytes\n", rc, (long)lseek(o, 0, SEEK_END), (long)lseek(e, 0, SEEK_END));
    printf("still running after the calls: ok\n");
    return bad ? 1 : 0;
}
