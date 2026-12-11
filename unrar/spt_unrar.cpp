// spt-ios: how the converter (pyios/nxios/rar.py) reads a RAR archive that sits inside a cloud file, without downloading it.
// spt_rar_vfile(name, size, cb, ctx) registers a name; UnRAR's file.cpp (through spt_io.hpp) then opens that name as a fake handle,
// and reads it with cb(ctx, offset, buffer, length). Everything else is UnRAR's own DLL API (dll.hpp: RAROpenArchiveEx, RARReadHeaderEx,
// RARProcessFileW, RARCloseArchive). This file does not include spt_io.hpp: its open / read / lseek / close are the real ones.
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdarg.h>
#include <string.h>
#include <sys/types.h>
#include <unistd.h>

typedef long long (*spt_read_cb)(void *ctx, long long off, void *buf, long long n);   // bytes read (0 = end), or -1 for an error

#define NVF 8
#define NFD 64
#define FAKE 0x40000000   // fake handles: far above any real descriptor

static struct { char name[1024]; long long size; spt_read_cb cb; void *ctx; } vf[NVF];
static struct { int v; long long pos; } fds[NFD];   // v: index in vf + 1; 0 = free
static pthread_mutex_t mu = PTHREAD_MUTEX_INITIALIZER;

// Registers name (replacing an earlier one of that name); cb == NULL removes it. 0 = done, -1 = no room / name too long.
extern "C" __attribute__((visibility("default"))) int spt_rar_vfile(const char *name, long long size, spt_read_cb cb, void *ctx) {
    int r = cb ? -1 : 0;
    pthread_mutex_lock(&mu);
    for (int i = 0; i < NVF; i++)
        if (vf[i].cb && !strcmp(vf[i].name, name)) { vf[i].cb = NULL; vf[i].name[0] = 0; }
    if (cb && strlen(name) < sizeof vf[0].name)
        for (int i = 0; i < NVF; i++)
            if (!vf[i].cb) { strcpy(vf[i].name, name); vf[i].size = size; vf[i].ctx = ctx; vf[i].cb = cb; r = 0; break; }
    pthread_mutex_unlock(&mu);
    return r;
}

static int fake(int fd) { return fd >= FAKE && fd < FAKE + NFD && fds[fd - FAKE].v ? fd - FAKE : -1; }

extern "C" int spt_open(const char *name, int flags, ...) {
    if ((flags & O_ACCMODE) == O_RDONLY) {
        pthread_mutex_lock(&mu);
        for (int i = 0; i < NVF; i++)
            if (vf[i].cb && !strcmp(vf[i].name, name)) {
                for (int k = 0; k < NFD; k++)
                    if (!fds[k].v) { fds[k].v = i + 1; fds[k].pos = 0; pthread_mutex_unlock(&mu); return FAKE + k; }
                pthread_mutex_unlock(&mu); errno = EMFILE; return -1;
            }
        pthread_mutex_unlock(&mu);
    }
    int mode = 0;
    if (flags & O_CREAT) { va_list ap; va_start(ap, flags); mode = va_arg(ap, int); va_end(ap); }
    return open(name, flags, mode);
}

extern "C" ssize_t spt_read(int fd, void *buf, size_t n) {
    int k = fake(fd);
    if (k < 0) return read(fd, buf, n);
    int i = fds[k].v - 1;
    long long pos = fds[k].pos, size = vf[i].size;
    if (!vf[i].cb) { errno = EBADF; return -1; }
    if (pos >= size) return 0;
    if ((long long)n > size - pos) n = (size_t)(size - pos);
    long long got = vf[i].cb(vf[i].ctx, pos, buf, (long long)n);
    if (got < 0 || got > (long long)n) { errno = EIO; return -1; }
    fds[k].pos = pos + got;
    return (ssize_t)got;
}

extern "C" off_t spt_lseek(int fd, off_t off, int how) {
    int k = fake(fd);
    if (k < 0) return lseek(fd, off, how);
    long long base = how == SEEK_SET ? 0 : how == SEEK_CUR ? fds[k].pos : how == SEEK_END ? vf[fds[k].v - 1].size : -1;
    if (base < 0 || base + (long long)off < 0) { errno = EINVAL; return -1; }
    return (off_t)(fds[k].pos = base + (long long)off);
}

extern "C" int spt_close(int fd) {
    int k = fake(fd);
    if (k < 0) return close(fd);
    pthread_mutex_lock(&mu); fds[k].v = 0; pthread_mutex_unlock(&mu);
    return 0;
}
