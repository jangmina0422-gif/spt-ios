# This repository's changes to the engine (upstream/nxnative), applied by tools/sync_upstream.py after each copy. Each edit must match exactly once, or the sync stops,
# so an engine update that moves the code is noticed instead of silently losing a change.
#   On-device MSL: an IPA converted on an iPhone carries MSL source where a .metallib would be (no Apple Metal compiler on the phone, see pyios/nxios/tools.py);
#   the host compiles it when it loads the library (tools/local/mtl_srclib.m, added as dm/gfx/nvn/mtl_srclib.*).
# Usage: python tools/local_patches.py <upstream/nxnative>
import os, shutil, sys
DST = sys.argv[1]
HERE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'local')

def edit(rel, old, new, count=1):
    p = os.path.join(DST, rel)
    with open(p, encoding='utf-8') as f: s = f.read()
    n = s.count(old)
    if n != count: sys.exit(f'local_patches: {rel}: expected {count} match(es), found {n}: {old[:80]!r}')
    with open(p, 'w', encoding='utf-8') as f: f.write(s.replace(old, new))

for f in ('mtl_srclib.h', 'mtl_srclib.m'): shutil.copy2(os.path.join(HERE, f), os.path.join(DST, 'dm/gfx/nvn', f))
edit('dm/gfx/nvn/nvn_mtl.m', '#include "host_msl.h"', '#include "host_msl.h"\n#include "mtl_srclib.h"   // spt-ios: MSL source libraries from an IPA converted on an iPhone')
edit('dm/gfx/nvn/nvn_mtl.m', 'id<MTLLibrary> lib = lib_tag_bytes([g_dev newLibraryWithData:d error:err], bytes, sz);',
     'id<MTLLibrary> lib = lib_tag_bytes(dm_mtl_library_data(g_dev, d, err), bytes, sz);   // spt-ios: a metallib or MSL source')
edit('dm/gfx/nvn/nvn_mtl.m', '''        return nil;
    }
    id<MTLLibrary> lib = [g_dev newLibraryWithData:d error:err];''', '''        return nil;
    }
    id<MTLLibrary> lib = dm_mtl_library_data(g_dev, d, err);   // spt-ios: a metallib or MSL source''')
# spt-ios: the converter's default for which touch controls show (DM_TOUCH_HIDE in the game's dm/env.txt: lstick,dpad,rstick,l3r3);
# the player's own choice in the in-game menu (NSUserDefaults DmPadShow) still wins, and Reset goes back to the converter's default
edit('dm/ios/Sources/DmGamepad.m', '''- (void)loadCustomPrefs {
    if (_ignoreSaved) return;''', '''static void dm_touch_hide_env(BOOL *h) {   // spt-ios: DM_TOUCH_HIDE=dpad,rstick,... (the converter's default for the touch controls)
    const char *v = getenv("DM_TOUCH_HIDE");
    if (!v || !*v) return;
    static const char *const names[P_N] = {"lstick", "dpad", "rstick", "l3r3"};
    for (int c = 0; c < P_N; c++) {
        size_t n = strlen(names[c]);
        for (const char *p = v; (p = strstr(p, names[c])); p += n)
            if ((p == v || p[-1] == ',' || p[-1] == ' ') && (p[n] == 0 || p[n] == ',' || p[n] == ' ')) { h[c] = YES; break; }
    }
}
- (void)loadCustomPrefs {
    dm_touch_hide_env(_hidden);
    if (_ignoreSaved) return;''')
edit('dm/ios/Sources/DmGamepad.m', '''    if (any) [d setObject:a forKey:k_show_key]; else [d removeObjectForKey:k_show_key];''',
     '''    if (any || getenv("DM_TOUCH_HIDE")) [d setObject:a forKey:k_show_key]; else [d removeObjectForKey:k_show_key];   // spt-ios: with a converter default, "all shown" is a choice to keep''')
edit('dm/ios/Sources/DmGamepad.m', '''    _swapFace = NO;
    memset(_hidden, 0, sizeof _hidden);''', '''    _swapFace = NO;
    memset(_hidden, 0, sizeof _hidden);
    dm_touch_hide_env(_hidden);   // spt-ios: Reset goes back to the converter's default''')
# spt-ios: RGB9E5Float colour attachments take only an all-or-nothing write mask
edit('dm/gfx/nvn/nvn_mtl.m', '''static id<MTLRenderPipelineState> dev_rps(MTLRenderPipelineDescriptor *d, NSError **out) {
    if (!d.vertexFunction) return missing_pipeline_function(@"vertex", out);''', '''// spt-ios: an RGB9E5Float colour attachment takes only an all-or-nothing write mask: Metal asserts on any other ("the pixelformat MTLPixelFormatRGB9E5Float for this render target
// requires MTLColorWriteMaskAll or MTLColorWriteMaskNone", an A14's pipeline prewarm of 04008E001F098000 with a red-only mask, the R32_UI view's mask on the base format).
// The format has no alpha: a mask with any colour channel becomes All, one without becomes None. Every classic compile goes through here (dev_rps, dev_mps), and pso_desc's own masks too
static MTLColorWriteMask wmask_fit(MTLPixelFormat pf, MTLColorWriteMask m) {
    if (pf != MTLPixelFormatRGB9E5Float || m == MTLColorWriteMaskAll || m == MTLColorWriteMaskNone || m == MTLColorWriteMaskUnspecialized) return m;
    return (m & (MTLColorWriteMaskRed | MTLColorWriteMaskGreen | MTLColorWriteMaskBlue)) ? MTLColorWriteMaskAll : MTLColorWriteMaskNone;
}
static void wmask_fit_all(MTLRenderPipelineColorAttachmentDescriptorArray *a) {
    for (NSUInteger i = 0; i < 8; i++) { MTLRenderPipelineColorAttachmentDescriptor *c = a[i]; MTLColorWriteMask m = wmask_fit(c.pixelFormat, c.writeMask); if (m != c.writeMask) c.writeMask = m; }
}
static id<MTLRenderPipelineState> dev_rps(MTLRenderPipelineDescriptor *d, NSError **out) {
    if (!d.vertexFunction) return missing_pipeline_function(@"vertex", out);
    wmask_fit_all(d.colorAttachments);''')
edit('dm/gfx/nvn/nvn_mtl.m', '''    if (!d.fragmentFunction) return missing_pipeline_function(@"mesh fragment", out);
    plain_compile_begin();''', '''    if (!d.fragmentFunction) return missing_pipeline_function(@"mesh fragment", out);
    wmask_fit_all(d.colorAttachments);   // spt-ios
    plain_compile_begin();''')
edit('dm/gfx/nvn/nvn_mtl.m', '''        c.writeMask = (m & 1 ? MTLColorWriteMaskRed : 0) | (m & 2 ? MTLColorWriteMaskGreen : 0) | (m & 4 ? MTLColorWriteMaskBlue : 0) | (m & 8 ? MTLColorWriteMaskAlpha : 0);
        // Integer targets''', '''        c.writeMask = (m & 1 ? MTLColorWriteMaskRed : 0) | (m & 2 ? MTLColorWriteMaskGreen : 0) | (m & 4 ? MTLColorWriteMaskBlue : 0) | (m & 8 ? MTLColorWriteMaskAlpha : 0);
        c.writeMask = wmask_fit(c.pixelFormat, c.writeMask);   // spt-ios: RGB9E5 takes All or None (wmask_fit); the Metal 4 descriptors copy this
        // Integer targets''')
print('local patches applied')
