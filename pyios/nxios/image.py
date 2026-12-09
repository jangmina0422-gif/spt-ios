# App icons from the game's icon.jpg: on the iPhone with ImageIO / CoreGraphics through ctypes (no Pillow there), elsewhere (a test bed) with Pillow.
#   icons(src, app_dir) writes the loose PNG icons that Info.plist's CFBundleIcons names (no asset catalog: actool is a Mac tool) and returns the plist entries
import ctypes, ctypes.util, os, sys

SIZES = [('AppIcon60x60@2x.png', 120), ('AppIcon60x60@3x.png', 180), ('AppIcon76x76@2x~ipad.png', 152), ('AppIcon83.5x83.5@2x~ipad.png', 167)]
PLIST = {'CFBundleIcons': {'CFBundlePrimaryIcon': {'CFBundleIconFiles': ['AppIcon60x60']}},
         'CFBundleIcons~ipad': {'CFBundlePrimaryIcon': {'CFBundleIconFiles': ['AppIcon60x60', 'AppIcon76x76', 'AppIcon83.5x83.5']}}}


class CGRect(ctypes.Structure):
    _fields_ = [('x', ctypes.c_double), ('y', ctypes.c_double), ('w', ctypes.c_double), ('h', ctypes.c_double)]


def _apple():
    fw = lambda n: ctypes.CDLL(f'/System/Library/Frameworks/{n}.framework/{n}')
    cf, cg, io = fw('CoreFoundation'), fw('CoreGraphics'), fw('ImageIO')
    P = ctypes.c_void_p
    def sig(lib, name, res, *args):
        f = getattr(lib, name); f.restype = res; f.argtypes = list(args); return f
    return dict(
        url=sig(cf, 'CFURLCreateFromFileSystemRepresentation', P, P, ctypes.c_char_p, ctypes.c_long, ctypes.c_bool),
        str=sig(cf, 'CFStringCreateWithCString', P, P, ctypes.c_char_p, ctypes.c_uint32),
        release=sig(cf, 'CFRelease', None, P),
        src=sig(io, 'CGImageSourceCreateWithURL', P, P, P),
        img=sig(io, 'CGImageSourceCreateImageAtIndex', P, P, ctypes.c_size_t, P),
        dst=sig(io, 'CGImageDestinationCreateWithURL', P, P, P, ctypes.c_size_t, P),
        add=sig(io, 'CGImageDestinationAddImage', None, P, P, P),
        fin=sig(io, 'CGImageDestinationFinalize', ctypes.c_bool, P),
        rgb=sig(cg, 'CGColorSpaceCreateDeviceRGB', P),
        ctx=sig(cg, 'CGBitmapContextCreate', P, P, ctypes.c_size_t, ctypes.c_size_t, ctypes.c_size_t, ctypes.c_size_t, P, ctypes.c_uint32),
        quality=sig(cg, 'CGContextSetInterpolationQuality', None, P, ctypes.c_int),
        draw=sig(cg, 'CGContextDrawImage', None, P, CGRect, P),
        snap=sig(cg, 'CGBitmapContextCreateImage', P, P),
    )


def _resize_apple(src, outs):
    f = _apple()
    def url(p): b = os.fsencode(p); return f['url'](None, b, len(b), False)
    u = url(src); s = f['src'](u, None); f['release'](u)
    if not s: raise OSError(f'ImageIO cannot open {src}')
    img = f['img'](s, 0, None); f['release'](s)
    if not img: raise OSError(f'ImageIO cannot decode {src}')
    cs = f['rgb'](); png = f['str'](None, b'public.png', 0x08000100)
    try:
        for path, n in outs:
            c = f['ctx'](None, n, n, 8, 0, cs, 5)   # kCGImageAlphaNoneSkipLast: an opaque icon
            f['quality'](c, 3); f['draw'](c, CGRect(0, 0, n, n), img)
            out = f['snap'](c); f['release'](c)
            u = url(path); d = f['dst'](u, png, 1, None); f['release'](u)
            f['add'](d, out, None); ok = f['fin'](d); f['release'](d); f['release'](out)
            if not ok: raise OSError(f'ImageIO cannot write {path}')
    finally:
        f['release'](png); f['release'](cs); f['release'](img)


def icons(src, app):
    outs = [(os.path.join(app, n), s) for n, s in SIZES]
    if sys.platform == 'ios' or os.path.exists('/System/Library/Frameworks/ImageIO.framework'): _resize_apple(src, outs)
    else:
        from PIL import Image
        im = Image.open(src).convert('RGB')
        for p, n in outs: im.resize((n, n), Image.LANCZOS).save(p, 'PNG')
    return PLIST
