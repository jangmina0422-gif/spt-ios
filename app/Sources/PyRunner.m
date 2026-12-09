// The embedded Python (Python.framework, built from the official CPython source): started once, then each conversion runs nxios.app.run() on its own thread.
// The thread gets a 16 MB stack (deeply nested code in the pipeline; the default secondary-thread stack is 512 KB).
#import <Foundation/Foundation.h>
#include <Python/Python.h>
#import "PyRunner.h"

static BOOL g_ready;

static NSString *start_python(NSString *bundle) {
    PyPreConfig pre; PyPreConfig_InitPythonConfig(&pre);
    pre.utf8_mode = 1;
    PyStatus s = Py_PreInitialize(&pre);
    if (PyStatus_Exception(s)) return [NSString stringWithFormat:@"Python pre-init: %s", s.err_msg ?: "?"];
    PyConfig c; PyConfig_InitPythonConfig(&c);
    c.write_bytecode = 0; c.install_signal_handlers = 0; c.parse_argv = 0; c.user_site_directory = 0;
    NSString *py = [bundle stringByAppendingPathComponent:@"python"];
    NSString *lib = [py stringByAppendingPathComponent:@"lib/python3.14"];
#define SET(field, str) do { s = PyConfig_SetBytesString(&c, &c.field, [(str) UTF8String]); if (PyStatus_Exception(s)) goto fail; } while (0)
    SET(home, py);
    SET(executable, [bundle stringByAppendingPathComponent:@"python3"]);   // the pipeline starts "python3 script.py" by this name: nxios.proc runs it in a thread
    SET(program_name, @"python3");
    c.module_search_paths_set = 1;
    for (NSString *p in @[lib, [lib stringByAppendingPathComponent:@"lib-dynload"], [py stringByAppendingPathComponent:@"site-packages"], [bundle stringByAppendingPathComponent:@"pyios"]]) {
        wchar_t *w = Py_DecodeLocale(p.UTF8String, NULL);
        s = PyWideStringList_Append(&c.module_search_paths, w); PyMem_RawFree(w);
        if (PyStatus_Exception(s)) goto fail;
    }
    s = Py_InitializeFromConfig(&c);
    if (PyStatus_Exception(s)) goto fail;
    PyConfig_Clear(&c);
    PyEval_SaveThread();   // the conversion threads take the GIL with PyGILState_Ensure
    return nil;
fail:
    PyConfig_Clear(&c);
    return [NSString stringWithFormat:@"Python init: %s", s.err_msg ?: "?"];
}

void nxr_run(NSString *bundle, NSString *job, void (^done)(int rc, NSString *err)) {
    NSThread *t = [[NSThread alloc] initWithBlock:^{
        NSString *err = nil; int rc = 0;
        if (!g_ready) { err = start_python(bundle); g_ready = err == nil; }
        if (g_ready) {
            setenv("NXAPP_JOB", job.UTF8String, 1);
            PyGILState_STATE g = PyGILState_Ensure();
            // Anything that goes wrong before nxios.app.run() opens the log (an import, the job file) is written to the log and to <job>.err, so the app can show it
            rc = PyRun_SimpleString(
                "import os, json, traceback\n"
                "try:\n"
                "    import nxios.app\n"
                "    nxios.app.run()\n"
                "except BaseException:\n"
                "    _t = traceback.format_exc()\n"
                "    try:\n"
                "        with open(json.load(open(os.environ['NXAPP_JOB'], encoding='utf-8'))['log'], 'a', encoding='utf-8') as _f: _f.write(_t)\n"
                "    except BaseException: pass\n"
                "    with open(os.environ['NXAPP_JOB'] + '.err', 'w', encoding='utf-8') as _f: _f.write(_t)\n"
                "    raise RuntimeError('nxios failed') from None\n");
            PyGILState_Release(g);
        } else rc = -1;
        dispatch_async(dispatch_get_main_queue(), ^{ done(rc, err); });
    }];
    t.stackSize = 16 << 20;
    t.qualityOfService = NSQualityOfServiceUserInitiated;
    [t start];
}
