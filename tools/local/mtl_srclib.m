// See mtl_srclib.h: a shader library that holds either a metallib or MSL source (spt-ios, tools/local_patches.py)
#import <Foundation/Foundation.h>
#include <string.h>
#include "mtl_srclib.h"

static MTLCompileOptions *source_options(void) {   // dm/ios/tools/ios_metal.py: -fmetal-math-mode=relaxed -fpreserve-invariance
    static MTLCompileOptions *o; static dispatch_once_t once;
    dispatch_once(&once, ^{
        MTLCompileOptions *x = [MTLCompileOptions new];
        x.mathMode = MTLMathModeRelaxed;
        x.preserveInvariance = YES;
        o = x;
    });
    return o;
}

id<MTLLibrary> dm_mtl_library_data(id<MTLDevice> dev, dispatch_data_t data, NSError **err) {
    const void *bytes = NULL; size_t len = 0;
    dispatch_data_t flat = dispatch_data_create_map(data, &bytes, &len);   // contiguous data (a file or a slice of one mapping): no copy
    if (len >= 4 && memcmp(bytes, "MTLB", 4) == 0) return [dev newLibraryWithData:data error:err];
    NSString *src = bytes ? [[NSString alloc] initWithBytes:bytes length:len encoding:NSUTF8StringEncoding] : nil;
    (void)flat;
    if (!src) { if (err) *err = [NSError errorWithDomain:@"dm" code:1 userInfo:@{NSLocalizedDescriptionKey: @"neither a metallib nor UTF-8 MSL source"}]; return nil; }
    NSError *e = nil;
    id<MTLLibrary> lib = [dev newLibraryWithSource:src options:source_options() error:&e];
    if (!lib && err) *err = e;   // with a library, e holds only the compiler's warnings
    return lib;
}
