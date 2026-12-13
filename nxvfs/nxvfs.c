// iPhone / iPad 版：转换时边读边转（不把云盘里的游戏文件下载到本机）。照着安卓版 mina2 app/native/sptvfs.c 做的：
//
// 转换器在游戏文件夹里放和云盘文件一样大的「空壳」文件（稀疏文件，不占空间）；转换程序（App 里的 Python、nxtools.dylib 里的 nx_extract）
// 读空壳文件时不读磁盘，而是问本机 127.0.0.1:<端口> 上转换器的云盘读取服务（nxios/pan.py 的 Vfs：分块、并行、预读）。
// iOS 没有 LD_PRELOAD：nxvfs_start() 改写 App 里各个程序（Python.framework、nxtools.dylib…）导入表里 open / read / pread / close… 的地址
// （fishhook 的做法：只改数据页里的指针，不生成代码，签过名的 App 也能这样做），以后加载的也一样。
// fstat / lseek 用真的空壳文件（大小、位置都对）。mmap、sendfile 对空壳文件报错；fcopyfile / copyfile 改成一块块地读了再写。
//
// 协议（和安卓版一样）：请求一行 "<相对目录的路径>\t<偏移>\t<长度>\n"；回答 8 字节小端 int64 n（n >= 0：后面跟 n 字节；n < 0：-errno）。
//
// 编译（不用 Mac；tools/build_nxvfs.sh）：clang -target arm64-apple-ios15.0 -isysroot <iOS SDK> -dynamiclib -fuse-ld=lld -install_name @rpath/nxvfs.dylib
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <mach-o/loader.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <arpa/inet.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/_types/_iovec_t.h>   // sys/uio.h 不在宿主工具包的 SDK 里
#include <unistd.h>

// copyfile.h 不在 iOS SDK 里（函数在 libSystem 里）：用到的这几样自己写
typedef struct _copyfile_state *copyfile_state_t;
typedef uint32_t copyfile_flags_t;
#define COPYFILE_DATA (1 << 3)

// mach-o/nlist.h 也不在宿主工具包的 SDK 里
struct nlist_64 { union { uint32_t n_strx; } n_un; uint8_t n_type; uint8_t n_sect; uint16_t n_desc; uint64_t n_value; };

#define MAXFD 65536
#define MAXREQ (16 << 20)

typedef struct { char *rel; dev_t dev; ino_t ino; off_t size; } vf_t;   // 不释放：别的线程可能还拿着指针（一次转换几千次打开，无所谓）

static char g_dir[PATH_MAX]; static size_t g_dirlen; static atomic_int g_port; static atomic_int g_on;
static char g_app[PATH_MAX]; static size_t g_applen;
static _Atomic(vf_t *) g_fd[MAXFD];
static __thread int t_sock = -1;
static atomic_long g_reads, g_bytes;

// ---------------------------------------------------------------- 真的函数（libSystem 里的）
typedef int (*open_f)(const char *, int, ...);
typedef int (*openat_f)(int, const char *, int, ...);
typedef int (*close_f)(int);
typedef ssize_t (*read_f)(int, void *, size_t);
typedef ssize_t (*pread_f)(int, void *, size_t, off_t);
typedef ssize_t (*readv_f)(int, const struct iovec *, int);
typedef ssize_t (*preadv_f)(int, const struct iovec *, int, off_t);
typedef int (*dup_f)(int);
typedef int (*dup2_f)(int, int);
typedef int (*fcntl_f)(int, int, ...);
typedef void *(*mmap_f)(void *, size_t, int, int, int, off_t);
typedef int (*sendfile_f)(int, int, off_t, off_t *, struct sf_hdtr *, int);
typedef int (*fcopyfile_f)(int, int, copyfile_state_t, copyfile_flags_t);
typedef int (*copyfile_f)(const char *, const char *, copyfile_state_t, copyfile_flags_t);

static open_f r_open, r_open_nc; static openat_f r_openat, r_openat_nc; static close_f r_close, r_close_nc;
static read_f r_read, r_read_nc; static pread_f r_pread, r_pread_nc; static readv_f r_readv, r_readv_nc; static preadv_f r_preadv, r_preadv_nc;
static dup_f r_dup; static dup2_f r_dup2; static fcntl_f r_fcntl, r_fcntl_nc; static mmap_f r_mmap; static sendfile_f r_sendfile;
static fcopyfile_f r_fcopyfile; static copyfile_f r_copyfile;

#define SYM(v, n) v = (__typeof__(v))dlsym(RTLD_DEFAULT, n)
static void load_real(void) {
    SYM(r_open, "open"); SYM(r_open_nc, "open$NOCANCEL"); SYM(r_openat, "openat"); SYM(r_openat_nc, "openat$NOCANCEL");
    SYM(r_close, "close"); SYM(r_close_nc, "close$NOCANCEL");
    SYM(r_read, "read"); SYM(r_read_nc, "read$NOCANCEL"); SYM(r_pread, "pread"); SYM(r_pread_nc, "pread$NOCANCEL");
    SYM(r_readv, "readv"); SYM(r_readv_nc, "readv$NOCANCEL"); SYM(r_preadv, "preadv"); SYM(r_preadv_nc, "preadv$NOCANCEL");
    SYM(r_dup, "dup"); SYM(r_dup2, "dup2"); SYM(r_fcntl, "fcntl"); SYM(r_fcntl_nc, "fcntl$NOCANCEL");
    SYM(r_mmap, "mmap"); SYM(r_sendfile, "sendfile"); SYM(r_fcopyfile, "fcopyfile"); SYM(r_copyfile, "copyfile");
    if (!r_open_nc) r_open_nc = r_open; if (!r_openat_nc) r_openat_nc = r_openat; if (!r_close_nc) r_close_nc = r_close;
    if (!r_read_nc) r_read_nc = r_read; if (!r_pread_nc) r_pread_nc = r_pread; if (!r_readv_nc) r_readv_nc = r_readv;
    if (!r_preadv_nc) r_preadv_nc = r_preadv; if (!r_fcntl_nc) r_fcntl_nc = r_fcntl;
}

// ---------------------------------------------------------------- 空壳文件的 fd
static void mark(int fd, int flags) {
    if (!atomic_load(&g_on) || fd < 0 || fd >= MAXFD || (flags & O_ACCMODE) != O_RDONLY) return;
    char buf[PATH_MAX];
    if (r_fcntl(fd, F_GETPATH, buf) == -1) return;
    size_t n = strlen(buf);
    if (n <= g_dirlen + 1 || strncmp(buf, g_dir, g_dirlen) || buf[g_dirlen] != '/') return;
    if (strchr(buf + g_dirlen + 1, '/')) return;   // 空壳只放在这一层；子文件夹里（<id>_build/ 里解压出来的 NSP 等）是真文件
    struct stat st; if (fstat(fd, &st) || !S_ISREG(st.st_mode)) return;
    vf_t *v = malloc(sizeof *v); if (!v) return;
    v->rel = strdup(buf + g_dirlen + 1); v->dev = st.st_dev; v->ino = st.st_ino; v->size = st.st_size;
    if (!v->rel) { free(v); return; }
    atomic_store(&g_fd[fd], v);
}

static vf_t *get(int fd) {
    if (fd < 0 || fd >= MAXFD) return NULL;
    vf_t *v = atomic_load(&g_fd[fd]); if (!v) return NULL;
    struct stat st;   // fd 号被别的途径关掉又复用了：不再当空壳文件
    if (fstat(fd, &st) || st.st_ino != v->ino || st.st_dev != v->dev) { atomic_compare_exchange_strong(&g_fd[fd], &v, NULL); return NULL; }
    return v;
}
static void unmark(int fd) { if (fd >= 0 && fd < MAXFD) atomic_store(&g_fd[fd], NULL); }
static void copymark(int from, int to) { vf_t *v = get(from); if (v && to >= 0 && to < MAXFD) atomic_store(&g_fd[to], v); }

// ---------------------------------------------------------------- 问云盘读取服务
static int sendall(int s, const void *b, size_t n) {
    const char *p = b; while (n) { ssize_t k = send(s, p, n, 0); if (k < 0) { if (errno == EINTR) continue; return -1; } p += k; n -= (size_t)k; } return 0;
}
static int recvall(int s, void *b, size_t n) {
    char *p = b; while (n) { ssize_t k = recv(s, p, n, 0); if (k < 0) { if (errno == EINTR) continue; return -1; } if (k == 0) return -1; p += k; n -= (size_t)k; } return 0;
}
static int conn(void) {
    if (t_sock >= 0) return t_sock;
    int s = socket(AF_INET, SOCK_STREAM, 0); if (s < 0) return -1;
    r_fcntl(s, F_SETFD, FD_CLOEXEC);
    int one = 1; setsockopt(s, SOL_SOCKET, SO_NOSIGPIPE, &one, sizeof one);
    struct sockaddr_in a = {0}; a.sin_len = sizeof a; a.sin_family = AF_INET; a.sin_port = htons((uint16_t)atomic_load(&g_port)); a.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    if (connect(s, (struct sockaddr *)&a, sizeof a)) { r_close(s); return -1; }
    setsockopt(s, IPPROTO_TCP, TCP_NODELAY, &one, sizeof one);
    return t_sock = s;
}
static void drop(void) { if (t_sock >= 0) { r_close(t_sock); t_sock = -1; } }

static ssize_t vread(vf_t *v, void *buf, size_t n, off_t off) {
    if (off < 0) { errno = EINVAL; return -1; }
    if (off >= v->size || n == 0) return 0;
    if ((off_t)n > v->size - off) n = (size_t)(v->size - off);
    if (n > MAXREQ) n = MAXREQ;
    char req[PATH_MAX + 64]; int rl = snprintf(req, sizeof req, "%s\t%lld\t%zu\n", v->rel, (long long)off, n);
    if (rl <= 0 || rl >= (int)sizeof req) { errno = ENAMETOOLONG; return -1; }
    // 连不上、连接断了：重连再问（读是幂等的）。iOS 把转换器暂停（锁屏、切到别的 App）时会收回它的 socket，回到前台后这边的连接和
    // 读取服务的监听都作废了：服务那边重新开监听（同一个端口，换了端口会用 nxvfs_port 告诉这里），这里最多等 90 秒，不再试 3 次就报 EIO
    for (int attempt = 0, waits = 0; attempt < 1000 && waits < 450; attempt++) {
        if (!atomic_load(&g_on)) break;
        int s = conn(); if (s < 0) { waits++; usleep(200000); continue; }
        int64_t got;
        if (sendall(s, req, (size_t)rl) || recvall(s, &got, sizeof got)) { drop(); if (attempt) { waits++; usleep(200000); } continue; }
        if (got < 0) { errno = (int)-got; return -1; }
        if ((size_t)got > n || recvall(s, buf, (size_t)got)) { drop(); continue; }
        atomic_fetch_add(&g_reads, 1); atomic_fetch_add(&g_bytes, got);
        return (ssize_t)got;
    }
    errno = EIO; return -1;
}
static ssize_t vread_cur(int fd, vf_t *v, void *buf, size_t n) {
    off_t off = lseek(fd, 0, SEEK_CUR); if (off < 0) return -1;
    ssize_t r = vread(v, buf, n, off);
    if (r > 0) lseek(fd, off + r, SEEK_SET);
    return r;
}
static ssize_t vreadv(vf_t *v, const struct iovec *iov, int cnt, off_t off) {
    ssize_t total = 0;
    for (int i = 0; i < cnt; i++) {
        size_t want = iov[i].iov_len, done = 0;
        while (done < want) {
            ssize_t r = vread(v, (char *)iov[i].iov_base + done, want - done, off + total);
            if (r < 0) return total ? total : -1;
            if (r == 0) return total;
            done += (size_t)r; total += r;
        }
    }
    return total;
}

// ---------------------------------------------------------------- 替换函数
static mode_t va_mode(int flags, va_list ap) { return (flags & O_CREAT) ? (mode_t)va_arg(ap, int) : 0; }
static int h_open(const char *p, int fl, ...) { va_list ap; va_start(ap, fl); mode_t m = va_mode(fl, ap); va_end(ap); int fd = r_open(p, fl, m); mark(fd, fl); return fd; }
static int h_open_nc(const char *p, int fl, ...) { va_list ap; va_start(ap, fl); mode_t m = va_mode(fl, ap); va_end(ap); int fd = r_open_nc(p, fl, m); mark(fd, fl); return fd; }
static int h_openat(int d, const char *p, int fl, ...) { va_list ap; va_start(ap, fl); mode_t m = va_mode(fl, ap); va_end(ap); int fd = r_openat(d, p, fl, m); mark(fd, fl); return fd; }
static int h_openat_nc(int d, const char *p, int fl, ...) { va_list ap; va_start(ap, fl); mode_t m = va_mode(fl, ap); va_end(ap); int fd = r_openat_nc(d, p, fl, m); mark(fd, fl); return fd; }
static int h_close(int fd) { unmark(fd); return r_close(fd); }
static int h_close_nc(int fd) { unmark(fd); return r_close_nc(fd); }
static int h_dup(int fd) { int r = r_dup(fd); if (r >= 0) copymark(fd, r); return r; }
static int h_dup2(int fd, int to) { if (fd != to) unmark(to); int r = r_dup2(fd, to); if (r >= 0) copymark(fd, r); return r; }
static int fcntl_common(fcntl_f f, int fd, int cmd, va_list ap) {
    void *arg = va_arg(ap, void *);
    int r = f(fd, cmd, arg);
    if (r >= 0 && (cmd == F_DUPFD || cmd == F_DUPFD_CLOEXEC)) copymark(fd, r);
    return r;
}
static int h_fcntl(int fd, int cmd, ...) { va_list ap; va_start(ap, cmd); int r = fcntl_common(r_fcntl, fd, cmd, ap); va_end(ap); return r; }
static int h_fcntl_nc(int fd, int cmd, ...) { va_list ap; va_start(ap, cmd); int r = fcntl_common(r_fcntl_nc, fd, cmd, ap); va_end(ap); return r; }
static ssize_t h_read(int fd, void *b, size_t n) { vf_t *v = get(fd); return v ? vread_cur(fd, v, b, n) : r_read(fd, b, n); }
static ssize_t h_read_nc(int fd, void *b, size_t n) { vf_t *v = get(fd); return v ? vread_cur(fd, v, b, n) : r_read_nc(fd, b, n); }
static ssize_t h_pread(int fd, void *b, size_t n, off_t o) { vf_t *v = get(fd); return v ? vread(v, b, n, o) : r_pread(fd, b, n, o); }
static ssize_t h_pread_nc(int fd, void *b, size_t n, off_t o) { vf_t *v = get(fd); return v ? vread(v, b, n, o) : r_pread_nc(fd, b, n, o); }
static ssize_t readv_cur(int fd, vf_t *v, const struct iovec *iov, int cnt) {
    off_t off = lseek(fd, 0, SEEK_CUR); if (off < 0) return -1;
    ssize_t r = vreadv(v, iov, cnt, off); if (r > 0) lseek(fd, off + r, SEEK_SET); return r;
}
static ssize_t h_readv(int fd, const struct iovec *iov, int cnt) { vf_t *v = get(fd); return v ? readv_cur(fd, v, iov, cnt) : r_readv(fd, iov, cnt); }
static ssize_t h_readv_nc(int fd, const struct iovec *iov, int cnt) { vf_t *v = get(fd); return v ? readv_cur(fd, v, iov, cnt) : r_readv_nc(fd, iov, cnt); }
static ssize_t h_preadv(int fd, const struct iovec *iov, int cnt, off_t o) { vf_t *v = get(fd); return v ? vreadv(v, iov, cnt, o) : r_preadv(fd, iov, cnt, o); }
static ssize_t h_preadv_nc(int fd, const struct iovec *iov, int cnt, off_t o) { vf_t *v = get(fd); return v ? vreadv(v, iov, cnt, o) : r_preadv_nc(fd, iov, cnt, o); }
static void *h_mmap(void *a, size_t n, int prot, int fl, int fd, off_t o) {
    if (!(fl & MAP_ANON) && get(fd)) { errno = ENODEV; return MAP_FAILED; }
    return r_mmap(a, n, prot, fl, fd, o);
}
static int h_sendfile(int fd, int s, off_t o, off_t *len, struct sf_hdtr *h, int fl) {
    if (get(fd)) { errno = ENOTSUP; return -1; }
    return r_sendfile(fd, s, o, len, h, fl);
}
// 空壳文件的整份拷贝：一块块从云盘读，写进目标（只拷数据，不拷属性）
static int copy_out(vf_t *v, int to) {
    size_t bs = 4 << 20; char *buf = malloc(bs); if (!buf) { errno = ENOMEM; return -1; }
    off_t off = 0;
    while (off < v->size) {
        ssize_t r = vread(v, buf, bs, off); if (r <= 0) { free(buf); if (r == 0) errno = EIO; return -1; }
        for (ssize_t w = 0; w < r; ) { ssize_t k = write(to, buf + w, (size_t)(r - w)); if (k < 0) { if (errno == EINTR) continue; free(buf); return -1; } w += k; }
        off += r;
    }
    free(buf); return 0;
}
static int h_fcopyfile(int from, int to, copyfile_state_t st, copyfile_flags_t fl) {
    vf_t *v = get(from);
    if (!v) return r_fcopyfile(from, to, st, fl);
    if (!(fl & COPYFILE_DATA)) return 0;
    return copy_out(v, to);
}
static int h_copyfile(const char *from, const char *to, copyfile_state_t st, copyfile_flags_t fl) {
    if (from && atomic_load(&g_on)) {
        int fd = r_open(from, O_RDONLY); mark(fd, O_RDONLY); vf_t *v = fd >= 0 ? get(fd) : NULL;
        if (v) {
            int out = r_open(to, O_WRONLY | O_CREAT | O_TRUNC, 0644); int r = -1;
            if (out >= 0) { r = (fl & COPYFILE_DATA) ? copy_out(v, out) : 0; r_close(out); }
            unmark(fd); r_close(fd); return r;
        }
        if (fd >= 0) { unmark(fd); r_close(fd); }
    }
    return r_copyfile(from, to, st, fl);
}

// ---------------------------------------------------------------- 改写导入表（fishhook 的做法）
typedef struct { const char *name; void *rep; } hook_t;
static hook_t HOOKS[] = {
    {"_open", h_open}, {"_open$NOCANCEL", h_open_nc}, {"_openat", h_openat}, {"_openat$NOCANCEL", h_openat_nc},
    {"_close", h_close}, {"_close$NOCANCEL", h_close_nc}, {"_dup", h_dup}, {"_dup2", h_dup2},
    {"_fcntl", h_fcntl}, {"_fcntl$NOCANCEL", h_fcntl_nc},
    {"_read", h_read}, {"_read$NOCANCEL", h_read_nc}, {"_pread", h_pread}, {"_pread$NOCANCEL", h_pread_nc},
    {"_readv", h_readv}, {"_readv$NOCANCEL", h_readv_nc}, {"_preadv", h_preadv}, {"_preadv$NOCANCEL", h_preadv_nc},
    {"_mmap", h_mmap}, {"_sendfile", h_sendfile}, {"_fcopyfile", h_fcopyfile}, {"_copyfile", h_copyfile},
};
#define NHOOKS (sizeof HOOKS / sizeof HOOKS[0])
static atomic_int g_hooked_images, g_hooked_slots;
static const struct mach_header *g_self;

static void rebind_section(const struct section_64 *sec, intptr_t slide, const struct nlist_64 *symtab, const char *strtab, const uint32_t *indirect) {
    const uint32_t *idx = indirect + sec->reserved1;
    void **slots = (void **)((uintptr_t)slide + sec->addr);
    size_t n = sec->size / sizeof(void *);
    for (size_t i = 0; i < n; i++) {
        uint32_t si = idx[i];
        if (si == INDIRECT_SYMBOL_ABS || si == INDIRECT_SYMBOL_LOCAL || si == (INDIRECT_SYMBOL_LOCAL | INDIRECT_SYMBOL_ABS)) continue;
        const char *name = strtab + symtab[si].n_un.n_strx;
        for (size_t h = 0; h < NHOOKS; h++) {
            if (strcmp(name, HOOKS[h].name)) continue;
            if (slots[i] == HOOKS[h].rep) break;
            uintptr_t page = (uintptr_t)&slots[i] & ~(uintptr_t)(getpagesize() - 1);
            if (mprotect((void *)page, (size_t)getpagesize(), PROT_READ | PROT_WRITE)) break;   // __DATA_CONST 加载后是只读的
            slots[i] = HOOKS[h].rep; atomic_fetch_add(&g_hooked_slots, 1);
            break;
        }
    }
}

static void rebind_image(const struct mach_header *h, intptr_t slide) {
    if (h == g_self || h->magic != MH_MAGIC_64) return;
    Dl_info info; if (!dladdr(h, &info) || !info.dli_fname) return;
    const char *f = info.dli_fname, *a = g_app;   // 只改 App 自己的程序（路径可能一个带 /private、一个不带）
    if (!strncmp(f, "/private/", 9)) f += 8;
    if (!strncmp(a, "/private/", 9)) a += 8;
    if (!*a || strncmp(f, a, strlen(a))) return;
    const struct segment_command_64 *linkedit = NULL; const struct symtab_command *st = NULL; const struct dysymtab_command *dst = NULL;
    const struct load_command *lc = (const struct load_command *)((const struct mach_header_64 *)h + 1);
    for (uint32_t i = 0; i < h->ncmds; i++, lc = (const struct load_command *)((const char *)lc + lc->cmdsize)) {
        if (lc->cmd == LC_SEGMENT_64 && !strcmp(((const struct segment_command_64 *)lc)->segname, SEG_LINKEDIT)) linkedit = (const struct segment_command_64 *)lc;
        else if (lc->cmd == LC_SYMTAB) st = (const struct symtab_command *)lc;
        else if (lc->cmd == LC_DYSYMTAB) dst = (const struct dysymtab_command *)lc;
    }
    if (!linkedit || !st || !dst || !dst->nindirectsyms) return;
    uintptr_t base = (uintptr_t)slide + linkedit->vmaddr - linkedit->fileoff;
    const struct nlist_64 *symtab = (const struct nlist_64 *)(base + st->symoff);
    const char *strtab = (const char *)(base + st->stroff);
    const uint32_t *indirect = (const uint32_t *)(base + dst->indirectsymoff);
    lc = (const struct load_command *)((const struct mach_header_64 *)h + 1);
    int any = 0;
    for (uint32_t i = 0; i < h->ncmds; i++, lc = (const struct load_command *)((const char *)lc + lc->cmdsize)) {
        if (lc->cmd != LC_SEGMENT_64) continue;
        const struct segment_command_64 *seg = (const struct segment_command_64 *)lc;
        if (strcmp(seg->segname, SEG_DATA) && strcmp(seg->segname, "__DATA_CONST") && strcmp(seg->segname, "__AUTH_CONST") && strcmp(seg->segname, "__AUTH")) continue;
        const struct section_64 *sec = (const struct section_64 *)(seg + 1);
        for (uint32_t s = 0; s < seg->nsects; s++) {
            uint32_t type = sec[s].flags & SECTION_TYPE;
            if (type == S_LAZY_SYMBOL_POINTERS || type == S_NON_LAZY_SYMBOL_POINTERS) { rebind_section(&sec[s], slide, symtab, strtab, indirect); any = 1; }
        }
    }
    if (any) atomic_fetch_add(&g_hooked_images, 1);
}

static void on_add_image(const struct mach_header *h, intptr_t slide) { rebind_image(h, slide); }

// ---------------------------------------------------------------- 给 Python（ctypes）调用的
static pthread_once_t g_once = PTHREAD_ONCE_INIT;
static void install(void) {
    load_real();
    Dl_info me; if (dladdr((void *)install, &me)) g_self = (const struct mach_header *)me.dli_fbase;
    _dyld_register_func_for_add_image(on_add_image);   // 现有的和以后加载的都改
}

// app_dir：只改这个目录里的程序（App 包）；dir：空壳文件所在的目录；port：云盘读取服务的端口。返回改了多少个导入项
__attribute__((visibility("default"))) int nxvfs_start(const char *app_dir, const char *dir, int port) {
    if (!realpath(app_dir, g_app)) snprintf(g_app, sizeof g_app, "%s", app_dir);
    g_applen = strlen(g_app);
    if (!realpath(dir, g_dir)) snprintf(g_dir, sizeof g_dir, "%s", dir);
    g_dirlen = strlen(g_dir); while (g_dirlen > 1 && g_dir[g_dirlen - 1] == '/') g_dir[--g_dirlen] = 0;
    atomic_store(&g_port, port);
    pthread_once(&g_once, install);
    for (uint32_t i = 0; i < _dyld_image_count(); i++) rebind_image(_dyld_get_image_header(i), _dyld_get_image_vmaddr_slide(i));   // 后来又加载的
    atomic_store(&g_on, port > 0 && g_dirlen > 1);
    return atomic_load(&g_hooked_slots);
}

// 停止：不再把新打开的文件当空壳（导入表不改回去：替换函数对普通文件和原来一样）
__attribute__((visibility("default"))) void nxvfs_stop(void) {
    atomic_store(&g_on, 0);
    for (int i = 0; i < MAXFD; i++) atomic_store(&g_fd[i], NULL);
}

// 云盘读取服务换了端口（iOS 收回了它的监听、原来的端口一时拿不回来）
__attribute__((visibility("default"))) void nxvfs_port(int port) { if (port > 0) atomic_store(&g_port, port); }

__attribute__((visibility("default"))) long nxvfs_stat(int what) {
    switch (what) { case 0: return atomic_load(&g_hooked_images); case 1: return atomic_load(&g_hooked_slots); case 2: return atomic_load(&g_reads); default: return atomic_load(&g_bytes); }
}
