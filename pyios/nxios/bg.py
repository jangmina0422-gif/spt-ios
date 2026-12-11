# 后台继续：iOS 切到后台默认会暂停 App（CPU 停转）。转换时保持一个无声的音频会话，系统就允许 App 在后台一直跑下去
# （Info.plist 里 UIBackgroundModes 要有 audio，tools/patch_ipa.py 加了）。只在 iOS 上做；出任何错都安静跳过，绝不影响转换。
import os, sys, struct, tempfile


def _silent_wav():
    p = os.path.join(tempfile.gettempdir(), 'nxios-silence.wav')
    if not os.path.isfile(p):
        rate, secs = 8000, 1; n = rate * secs
        data = b'\0\0' * n
        hdr = b'RIFF' + struct.pack('<I', 36 + len(data)) + b'WAVEfmt ' + struct.pack('<IHHIIHH', 16, 1, 1, rate, rate * 2, 2, 16) + b'data' + struct.pack('<I', len(data))
        with open(p, 'wb') as f: f.write(hdr + data)
    return p


class _Keepalive:
    def __init__(self):
        import ctypes as C
        self.C = C
        self.objc = C.CDLL('/usr/lib/libobjc.A.dylib')
        C.CDLL('/System/Library/Frameworks/Foundation.framework/Foundation')
        C.CDLL('/System/Library/Frameworks/AVFAudio.framework/AVFAudio')
        self.objc.objc_getClass.restype = C.c_void_p; self.objc.objc_getClass.argtypes = [C.c_char_p]
        self.objc.sel_registerName.restype = C.c_void_p; self.objc.sel_registerName.argtypes = [C.c_char_p]
        self._send = C.cast(self.objc.objc_msgSend, C.c_void_p).value
        self.player = None

    def _cls(self, n): return self.objc.objc_getClass(n.encode())

    def _msg(self, obj, sel, *args, restype=None, argtypes=()):
        C = self.C
        f = C.CFUNCTYPE(restype or C.c_void_p, C.c_void_p, C.c_void_p, *argtypes)(self._send)
        return f(obj, self.objc.sel_registerName(sel.encode()), *args)

    def _nsstr(self, s): return self._msg(self._cls('NSString'), 'stringWithUTF8String:', s.encode(), argtypes=(self.C.c_char_p,))

    def start(self):
        C = self.C
        sess = self._msg(self._cls('AVAudioSession'), 'sharedInstance')
        # setCategory:withOptions:error:  playback + 和别的 App 混音（不打断音乐）。音量不设 0：iOS 一旦判定「没在真的放声音」就会收回后台音频、挂起 App（上一版的 bug）
        AVAudioSessionCategoryOptionMixWithOthers = 0x1
        ok = self._msg(sess, 'setCategory:withOptions:error:', self._nsstr('AVAudioSessionCategoryPlayback'), AVAudioSessionCategoryOptionMixWithOthers, None,
                       restype=C.c_bool, argtypes=(C.c_void_p, C.c_ulong, C.c_void_p))
        if not ok: self._msg(sess, 'setCategory:error:', self._nsstr('AVAudioSessionCategoryPlayback'), None, argtypes=(C.c_void_p, C.c_void_p))
        self._msg(sess, 'setActive:error:', True, None, restype=C.c_bool, argtypes=(C.c_bool, C.c_void_p))
        url = self._msg(self._cls('NSURL'), 'fileURLWithPath:', self._nsstr(_silent_wav()), argtypes=(C.c_void_p,))
        player = self._msg(self._cls('AVAudioPlayer'), 'alloc')
        player = self._msg(player, 'initWithContentsOfURL:error:', url, None, argtypes=(C.c_void_p, C.c_void_p))
        if not player: raise RuntimeError('AVAudioPlayer 建不出来')
        self._msg(player, 'retain')   # 别被回收
        self._msg(player, 'setNumberOfLoops:', -1, argtypes=(C.c_long,))   # 一直循环
        self._msg(player, 'prepareToPlay', restype=C.c_bool)
        if not self._msg(player, 'play', restype=C.c_bool): raise RuntimeError('播放不了')
        self.player = player

    def stop(self):
        try:
            if self.player: self._msg(self.player, 'stop')
            sess = self._msg(self._cls('AVAudioSession'), 'sharedInstance')
            self._msg(sess, 'setActive:error:', False, None, restype=self.C.c_bool, argtypes=(self.C.c_bool, self.C.c_void_p))
        except Exception: pass
        self.player = None


_ka = None


def start():
    """转换开始时调用：保持后台运行。返回 True = 成功"""
    global _ka
    if sys.platform != 'ios': return False
    try:
        _ka = _Keepalive(); _ka.start(); return True
    except Exception as e:
        print(f'nxios: 后台保持没能开启（{type(e).__name__}: {e}），切到后台仍会暂停', flush=True)
        _ka = None; return False


def stop():
    global _ka
    if _ka is not None:
        _ka.stop(); _ka = None
