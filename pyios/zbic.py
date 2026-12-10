# spt-ios: a stand-in for zbic (Nintendo's zstd variant in NSO modules from system 22.0.0 on; a C extension not built for iOS yet).
# The conversion only needs it for such a game; any other game never calls it. For one that does, the error below says why it stops.


def decompress(data, *args, **kwargs):
    raise RuntimeError('this game uses ZBIC-compressed code (Switch system 22.0.0 or later), which the iPad converter cannot read yet')
