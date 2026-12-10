# spt-ios: a stand-in for the zstandard package (a C extension, not built for iOS) on Python 3.14's own compression.zstd.
# Only what nsz -D (decompress) uses: ZstdDecompressor().stream_reader(f).read(n) and ZstdDecompressor().decompress(data). Compressing is not offered on iOS.
from compression import zstd as _zstd


class ZstdDecompressor:
    def __init__(self, *args, **kwargs): pass

    def stream_reader(self, source, read_size=None, read_across_frames=False, closefd=False):
        return _zstd.ZstdFile(source, 'rb')   # given a file object, ZstdFile leaves it open

    def decompress(self, data, max_output_size=0):
        return _zstd.decompress(data)


class _NoCompression:
    def __init__(self, *args, **kwargs):
        raise RuntimeError('zstd compression (nsz -C) is not available on iOS')


ZstdCompressor = ZstdCompressionParameters = _NoCompression
FLUSH_FRAME = 1
