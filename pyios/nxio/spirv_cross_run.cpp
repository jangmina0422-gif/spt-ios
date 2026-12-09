// spirv-cross's command line (main.cpp, built with -Dmain=spirv_cross_cli_main -include nxio.h) as an entry point of the app:
//   nx_spirv_cross_run(argc, argv, out_fd, err_fd): what it would print goes to out_fd / err_fd (the caller's files), exit() returns its code
#include <cstdio>
#include <exception>
#include <unistd.h>

int spirv_cross_cli_main(int argc, char *argv[]);

namespace { struct NxExit { int code; }; thread_local FILE *t_out, *t_err; }

extern "C" FILE *nxio_out(void) { return t_out ? t_out : stdout; }
extern "C" FILE *nxio_err(void) { return t_err ? t_err : stderr; }
extern "C" void nxio_exit(int code) { throw NxExit{code}; }

extern "C" __attribute__((visibility("default"))) int nx_spirv_cross_run(int argc, char **argv, int out_fd, int err_fd) {
    FILE *o = fdopen(dup(out_fd), "w"), *e = fdopen(dup(err_fd), "w");
    if (!o || !e) { if (o) fclose(o); if (e) fclose(e); return 70; }
    t_out = o; t_err = e;
    int rc;
    try { rc = spirv_cross_cli_main(argc, argv); }
    catch (const NxExit &x) { rc = x.code; }
    catch (const std::exception &x) { fprintf(e, "spirv-cross: %s\n", x.what()); rc = 1; }
    catch (...) { fprintf(e, "spirv-cross: unknown exception\n"); rc = 1; }
    t_out = t_err = nullptr;
    fclose(o); fclose(e);
    return rc;
}
