// Shader libraries that are either a compiled .metallib or MSL source in the same file. An IPA converted on an iPhone has no Apple Metal compiler: the converter writes each shader's
// MSL text where the .metallib would go (same name, so every path, cache and packing step stays as it is), and the host compiles it on the device the first time it is loaded (iOS keeps
// the compiled result in the app's Metal cache, so later launches are fast). A real metallib starts with the magic "MTLB"; anything else is taken as source.
#pragma once
#import <Metal/Metal.h>

// The library from the file's bytes (data owns them): newLibraryWithData for a metallib, else a source compile with the options ios_metal.py uses (relaxed math, preserved invariance)
id<MTLLibrary> dm_mtl_library(id<MTLDevice> dev, const void *bytes, size_t len, dispatch_data_t data, NSError **err);
// The same from a path (whole file read into memory and closed: no file descriptor stays open)
id<MTLLibrary> dm_mtl_library_at(id<MTLDevice> dev, const char *path, NSError **err);
