// nxspirv test (Mac build): --version output, a missing input file (spirv-cross calls exit(): the code must come back, the test keeps running), threads at once
#include <dlfcn.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

typedef int (*runf)(int, char **, int, int);
static runf run;

static long fsize(int fd) { return (long)lseek(fd, 0, SEEK_END); }

static void *th(void *arg) {
    char po[64], pe[64]; long id = (long)arg, bad = 0;
    snprintf(po, sizeof po, "/tmp/spo%ld", id); snprintf(pe, sizeof pe, "/tmp/spe%ld", id);
    for (int i = 0; i < 100; i++) {
        int o = open(po, O_CREAT | O_TRUNC | O_RDWR, 0644), e = open(pe, O_CREAT | O_TRUNC | O_RDWR, 0644);
        char *av[] = {"spirv-cross", "/nonexistent.spv", "--msl", NULL};
        int rc = run(3, av, o, e);
        if (rc == 0 || fsize(e) == 0 || fsize(o) != 0) bad++;
        close(o); close(e);
    }
    return (void *)bad;
}

int main(int argc, char **argv) {
    void *h = dlopen(argv[1], RTLD_NOW); if (!h) { fprintf(stderr, "%s\n", dlerror()); return 1; }
    run = (runf)dlsym(h, "nx_spirv_cross_run"); if (!run) { fprintf(stderr, "no nx_spirv_cross_run\n"); return 1; }
    int o = open("/tmp/sp_o", O_CREAT | O_TRUNC | O_RDWR, 0644), e = open("/tmp/sp_e", O_CREAT | O_TRUNC | O_RDWR, 0644);
    char *av[] = {"spirv-cross", "--version", NULL};
    int rc = run(2, av, o, e);
    char b[512] = {0}; lseek(o, 0, SEEK_SET); read(o, b, sizeof b - 1); char c[512] = {0}; lseek(e, 0, SEEK_SET); read(e, c, sizeof c - 1);
    printf("--version: rc %d, stdout [%.200s] stderr [%.200s]\n", rc, b, c);
    pthread_t t[4]; long bad = 0;
    for (long i = 0; i < 4; i++) pthread_create(&t[i], NULL, th, (void *)i);
    for (int i = 0; i < 4; i++) { void *r; pthread_join(t[i], &r); bad += (long)r; }
    printf("missing input: 4 threads x 100 runs, %ld bad (each must fail with its own error text and return)\n", bad);
    printf("still running: ok\n");
    return bad ? 1 : 0;
}
