// Forced into a command-line tool's main source (-include nxio.h) so that it can run as a function inside the app, several times at once on different threads:
// stdout / stderr are the calling thread's streams (set by the tool's *_run entry), printf goes to that stdout, exit() throws back to the entry instead of ending the app
#pragma once
#include <stdio.h>
#include <stdlib.h>
#ifdef __cplusplus
extern "C" {
#endif
FILE *nxio_out(void);
FILE *nxio_err(void);
__attribute__((noreturn)) void nxio_exit(int code);
#ifdef __cplusplus
}
#endif
#undef stdout
#undef stderr
#define stdout nxio_out()
#define stderr nxio_err()
#define printf(...) fprintf(stdout, __VA_ARGS__)
#define exit(c) nxio_exit(c)
