// iPhone 版编译器库：clang（编译，cc1 在进程内运行）和 ld64.lld（链接 iPhone 程序），App 在进程内调用。
//   nxcc_clang(argc, argv)：和命令行 clang 一样（argv[0] 写 "clang"）；只用来编译（-c），链接走 nxcc_ld64
//   nxcc_ld64(argc, argv)：和命令行 ld64.lld 一样
// 同一时间只能跑一个（LLVM 的命令行选项是全局的）：调用方自己排队
#include "lld/Common/Driver.h"
#include "llvm/Support/LLVMDriver.h"
#include "llvm/Support/raw_ostream.h"
#include <mutex>
#include <vector>

int clang_main(int argc, char **argv, const llvm::ToolContext &);
LLD_HAS_DRIVER(macho)

static std::mutex g_lock;

extern "C" __attribute__((visibility("default"))) int nxcc_clang(int argc, char **argv) {
    std::lock_guard<std::mutex> g(g_lock);
    llvm::ToolContext t{argv[0], nullptr, false};
    int rc = clang_main(argc, argv, t);
    llvm::outs().flush(); llvm::errs().flush();
    return rc;
}

extern "C" __attribute__((visibility("default"))) int nxcc_ld64(int argc, char **argv) {
    std::lock_guard<std::mutex> g(g_lock);
    std::vector<const char *> a(argv, argv + argc);
    lld::Result r = lld::lldMain(a, llvm::outs(), llvm::errs(), {{lld::Darwin, &lld::macho::link}});
    llvm::outs().flush(); llvm::errs().flush();
    return r.retCode;
}

extern "C" __attribute__((visibility("default"))) const char *nxcc_version(void) { return "clang/lld 21.1.8 (nxcc)"; }
