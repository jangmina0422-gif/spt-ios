// See mtl_srclib.h: a shader library file that holds either a metallib or MSL source
#import <Foundation/Foundation.h>
#include <fcntl.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>
#include "mtl_srclib.h"

static MTLCompileOptions *source_options(void) {   // dm/ios/tools/ios_metal.py: -fmetal-math-mode=relaxed -fpreserve-invariance
    static MTLCompileOptions *o; static dispatch_once_t once;
    dispatch_once(&once, ^{
        MTLCompileOptions *x = [MTLCompileOptions new];
        if (@available(iOS 18.0, macOS 15.0, *)) x.mathMode = MTLMathModeRelaxed; else x.fastMathEnabled = YES;
        x.preserveInvariance = YES;
        o = x;
    });
    return o;
}

id<MTLLibrary> dm_mtl_library(id<MTLDevice> dev, const void *bytes, size_t len, dispatch_data_t data, NSError **err) {
    if (len >= 4 && memcmp(bytes, "MTLB", 4) == 0) return [dev newLibraryWithData:data error:err];
    NSString *src = [[NSString alloc] initWithBytes:bytes length:len encoding:NSUTF8StringEncoding];
    if (!src) { if (err) *err = [NSError errorWithDomain:@"dm" code:1 userInfo:@{NSLocalizedDescriptionKey: @"neither a metallib nor UTF-8 MSL source"}]; return nil; }
    NSError *e = nil;
    id<MTLLibrary> lib = [dev newLibraryWithSource:src options:source_options() error:&e];
    if (!lib && err) *err = e;   // with a library, e holds only the compiler's warnings
    return lib;
}

id<MTLLibrary> dm_mtl_library_at(id<MTLDevice> dev, const char *path, NSError **err) {
    int fd = open(path, O_RDONLY); struct stat st;
    if (fd < 0 || fstat(fd, &st) || st.st_size <= 0) {
        int en = errno; if (fd >= 0) close(fd);
        if (err) *err = [NSError errorWithDomain:NSPOSIXErrorDomain code:en userInfo:@{NSLocalizedDescriptionKey: [NSString stringWithFormat:@"cannot open %s", path]}];
        return nil;
    }
    size_t len = (size_t)st.st_size; void *m = mmap(NULL, len, PROT_READ, MAP_PRIVATE, fd, 0); close(fd);
    if (m == MAP_FAILED) { if (err) *err = [NSError errorWithDomain:NSPOSIXErrorDomain code:errno userInfo:@{NSLocalizedDescriptionKey: [NSString stringWithFormat:@"mmap failed %s", path]}]; return nil; }
    dispatch_data_t d = dispatch_data_create(m, len, dispatch_get_global_queue(QOS_CLASS_UTILITY, 0), ^{ munmap(m, len); });
    return dm_mtl_library(dev, m, len, d, err);
}
