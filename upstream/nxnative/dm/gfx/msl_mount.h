// Zero-copy reader and page-aligned mapper for the optional DMMSLTR1 shader trailer appended to DM_ROMFS.
#pragma once
#include <stddef.h>
#include <stdio.h>
#include "../host/romfs_image.h"
#include "nvn/msl_image.h"
#ifdef __OBJC__
#import <Metal/Metal.h>
#include <dispatch/dispatch.h>
#include <sys/mman.h>
#endif

#ifdef __cplusplus
extern "C" {
#endif

// 1 when DM_ROMFS is a valid image carrying a DMMSLTR1 trailer, fills *out_footer when non-NULL.
__attribute__((visibility("hidden"))) int dm_msl_trailer_info(dm_msl_footer *out_footer);

// 1 when rel_path exists as a file in the mounted DM_ROMFS shader trailer (applying DM_PROGRAM fallback when multi_program is set).
__attribute__((visibility("hidden"))) int dm_msl_trailer_has(const char *rel_path);

// Reads rel_path into a NUL-terminated malloc buffer (*out_buf of *out_len + 1 bytes, caller frees *out_buf). 1 on success, 0 on miss or error.
__attribute__((visibility("hidden"))) int dm_msl_trailer_read(const char *rel_path, void **out_buf, size_t *out_len);

// Maps rel_path read-only with MAP_SHARED aligned down to getpagesize(). Caller munmaps (out->base, out->base_len). 1 on success, 0 on miss or error.
__attribute__((visibility("hidden"))) int dm_msl_trailer_map(const char *rel_path, msl_map *out);

// Closes the cached DM_ROMFS descriptor, frees the trailer index and resets state (called at gfx and shell teardown).
__attribute__((visibility("hidden"))) void dm_msl_trailer_teardown(void);

// Opens a shader table TSV from DM_MSL_DIR or falls back to the DMMSLTR1 trailer in DM_ROMFS.
// On success returns an open FILE * (caller closes it and frees *out_tbuf). When *out_from_trailer is 1 and
// the return value is NULL, the trailer existed but fmemopen failed.
static inline FILE *dm_msl_open_shader_tsv(const char *msl_dir, const char *rel_path, int fallback_when_dir_set,
                                           char *path_buf, size_t path_cap, void **out_tbuf, int *out_from_trailer) {
    *out_tbuf = NULL;
    if (out_from_trailer) *out_from_trailer = 0;
    int saved_errno = 0;
    if (msl_dir && *msl_dir) {
        snprintf(path_buf, path_cap, "%s/%s", msl_dir, rel_path);
        FILE *f = fopen(path_buf, "r");
        if (f) return f;
        saved_errno = errno;
        if (!fallback_when_dir_set) return NULL;
    }
    void *tbuf = NULL;
    size_t tlen = 0;
    if (!dm_msl_trailer_read(rel_path, &tbuf, &tlen)) {
        if (saved_errno) errno = saved_errno;
        return NULL;
    }
    if (out_from_trailer) *out_from_trailer = 1;
    if (!tlen) {
        free(tbuf);
        return fopen("/dev/null", "r");
    }
    FILE *f = fmemopen(tbuf, tlen, "r");
    if (!f) {
        free(tbuf);
        return NULL;
    }
    *out_tbuf = tbuf;
    return f;
}

#ifdef __OBJC__
// Loads a compiled .metallib directly from the DMMSLTR1 shader trailer via a page-aligned zero-copy mmap.
static inline id<MTLLibrary> dm_msl_trailer_new_library(id<MTLDevice> dev, const char *rel_path, int *out_mapped, NSError **err) {
    if (out_mapped) *out_mapped = 0;
    msl_map m;
    if (!dm_msl_trailer_map(rel_path, &m)) return nil;
    if (out_mapped) *out_mapped = 1;
    void *base = m.base;
    size_t base_len = m.base_len;
    dispatch_data_t dd = dispatch_data_create(m.data, m.size, dispatch_get_global_queue(QOS_CLASS_UTILITY, 0), ^{
        munmap(base, base_len);
    });
    return [dev newLibraryWithData:dd error:err];
}
#endif

#ifdef __cplusplus
}
#endif
