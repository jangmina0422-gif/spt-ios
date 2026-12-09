// Shader libraries that are either a compiled .metallib or MSL source in the same file. An IPA converted on an iPhone has no Apple Metal compiler: the converter writes each shader's
// MSL text where the .metallib would go (same name, so every path, cache and packing step stays as it is), and the host compiles it on the device the first time it is loaded (iOS keeps
// the compiled result in the app's Metal cache, so later launches are fast). A real metallib starts with the magic "MTLB"; anything else is taken as source.
// Added by spt-ios (tools/local_patches.py), not part of NX2Apple's engine.
#pragma once
#import <Metal/Metal.h>

// The library from a dispatch_data (a whole file or a slice of a shader image): newLibraryWithData for a metallib, else a source compile with the options ios_metal.py uses
id<MTLLibrary> dm_mtl_library_data(id<MTLDevice> dev, dispatch_data_t data, NSError **err);
