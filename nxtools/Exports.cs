// App 调用的两个入口：参数和命令行一样（argv[0] 是程序名）。异常写到 stderr，返回 1
using System;
using System.Runtime.InteropServices;

public static unsafe class Exports {
    [UnmanagedCallersOnly(EntryPoint = "nx_extract_main")]
    public static int NxExtract(int argc, byte** argv) => Call(argc, argv, a => P.Main(a));

    [UnmanagedCallersOnly(EntryPoint = "dmsh_xlate_main")]
    public static int Xlate(int argc, byte** argv) => Call(argc, argv, a => SwshXlate.Main(a));

    static int Call(int argc, byte** argv, Func<string[], int> main) {
        var a = new string[Math.Max(0, argc - 1)];
        for (int i = 1; i < argc; i++) a[i - 1] = Marshal.PtrToStringUTF8((IntPtr)argv[i]);
        try { int rc = main(a); Console.Out.Flush(); Console.Error.Flush(); return rc; }
        catch (Exception e) { Console.Error.WriteLine(e); Console.Error.Flush(); return 1; }
    }
}