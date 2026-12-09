// DMMSLTR1 shader trailer lookup helpers for NVN Metal (included at end of nvn_mtl.m).

static NSString *msl_trailer_rel(NSString *path) {
    if (!g_msl_dir || path.length <= g_msl_dir.length + 1 || ![path hasPrefix:g_msl_dir] || [path characterAtIndex:g_msl_dir.length] != '/') return nil;
    return [NSString stringWithFormat:@"b-%s/%@", DMSH_CHAIN, [path substringFromIndex:g_msl_dir.length + 1]];
}

static NSData *msl_trailer_data(NSString *path) {
    NSString *rel = msl_trailer_rel(path);
    void *buf = NULL; size_t len = 0;
    if (!rel || !dm_msl_trailer_read(rel.UTF8String, &buf, &len)) return nil;
    if (!len) { free(buf); return [NSData data]; }
    return [NSData dataWithBytesNoCopy:buf length:len freeWhenDone:YES];
}

static int msl_trailer_log_missing(void) {
    dm_msl_footer tf;
    if (dm_msl_trailer_has([NSString stringWithFormat:@"b-%s/inputs.tsv", DMSH_CHAIN].UTF8String)) {
        MLOG("shader libraries: embedded trailer in DM_ROMFS (b-%s)", DMSH_CHAIN);
        return 1;
    }
    if (dm_msl_trailer_info(&tf) && tf.chain_len) {
        MLOG("[RED] shader trailer in DM_ROMFS carries chain %.*s, expected b-%s", (int)tf.chain_len, tf.chain, DMSH_CHAIN);
        return 1;
    }
    return 0;
}

static int msl_trailer_lib_map(NSString *path, msl_map *out_map, int *out_in_trailer) {
    NSString *rel = msl_trailer_rel(path);
    if (rel && dm_msl_trailer_map(rel.UTF8String, out_map)) {
        if (out_in_trailer) *out_in_trailer = 1;
        return 1;
    }
    if (out_in_trailer) *out_in_trailer = rel && dm_msl_trailer_has(rel.UTF8String);
    return 0;
}

static int msl_trailer_has_path(NSString *path) {
    NSString *rel = msl_trailer_rel(path);
    return rel && dm_msl_trailer_has(rel.UTF8String);
}
