// App 调用的入口：参数和命令行一样（argv[0] 是程序名）。异常写到 stderr，返回 1
//   *_main(argc, argv)：输出到进程的 stdout / stderr
//   *_run(argc, argv, out_fd, err_fd)：输出到给定的文件描述符。Console 是整个进程共用的，这里换成按线程转发的 writer，
//     所以几个线程可以同时各跑一次（dmsh_build.py 同时翻译几批着色器，并从各自的 stderr 读结果）
using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using Microsoft.Win32.SafeHandles;

public static unsafe class Exports {
    [UnmanagedCallersOnly(EntryPoint = "nx_extract_main")]
    public static int NxExtract(int argc, byte** argv) => Call(argc, argv, a => P.Main(a));

    [UnmanagedCallersOnly(EntryPoint = "dmsh_xlate_main")]
    public static int Xlate(int argc, byte** argv) => Call(argc, argv, a => SwshXlate.Main(a));

    [UnmanagedCallersOnly(EntryPoint = "nx_extract_run")]
    public static int NxExtractRun(int argc, byte** argv, int outFd, int errFd) => Routed(argc, argv, outFd, errFd, a => P.Main(a));

    [UnmanagedCallersOnly(EntryPoint = "dmsh_xlate_run")]
    public static int XlateRun(int argc, byte** argv, int outFd, int errFd) => Routed(argc, argv, outFd, errFd, a => SwshXlate.Main(a));

    static string[] Args(int argc, byte** argv) {
        var a = new string[Math.Max(0, argc - 1)];
        for (int i = 1; i < argc; i++) a[i - 1] = Marshal.PtrToStringUTF8((IntPtr)argv[i]);
        return a;
    }

    static int Call(int argc, byte** argv, Func<string[], int> main) {
        try { int rc = main(Args(argc, argv)); Console.Out.Flush(); Console.Error.Flush(); return rc; }
        catch (Exception e) { Console.Error.WriteLine(e); Console.Error.Flush(); return 1; }
    }

    static int Routed(int argc, byte** argv, int outFd, int errFd, Func<string[], int> main) {
        ThreadWriter.Install();
        using var o = FdWriter(outFd); using var e = FdWriter(errFd);
        ThreadWriter.Out.Value = o; ThreadWriter.Err.Value = e;
        try { return main(Args(argc, argv)); }
        catch (Exception x) { e.WriteLine(x); return 1; }
        finally { o.Flush(); e.Flush(); ThreadWriter.Out.Value = null; ThreadWriter.Err.Value = null; }
    }

    static StreamWriter FdWriter(int fd) =>   // the fd stays the caller's (ownsHandle: false)
        new StreamWriter(new FileStream(new SafeFileHandle((IntPtr)fd, false), FileAccess.Write, 1), new UTF8Encoding(false)) { AutoFlush = false };
}

// Console.Out / Console.Error for the whole process: each write goes to the writer of the calling thread (set by Exports.Routed), else to the real stream
sealed class ThreadWriter : TextWriter {
    public static readonly ThreadLocal<TextWriter> Out = new(), Err = new();
    static int installed;
    readonly ThreadLocal<TextWriter> which; readonly TextWriter real;
    ThreadWriter(ThreadLocal<TextWriter> which, TextWriter real) { this.which = which; this.real = real; }
    public static void Install() {
        if (Interlocked.Exchange(ref installed, 1) != 0) return;
        Console.SetOut(new ThreadWriter(Out, Console.Out)); Console.SetError(new ThreadWriter(Err, Console.Error));
    }
    TextWriter W => which.Value ?? real;
    public override Encoding Encoding => Encoding.UTF8;
    public override void Write(char c) => W.Write(c);
    public override void Write(string s) => W.Write(s);
    public override void Write(char[] b, int i, int n) => W.Write(b, i, n);
    public override void WriteLine(string s) => W.WriteLine(s);
    public override void WriteLine() => W.WriteLine();
    public override void Flush() => W.Flush();
}
