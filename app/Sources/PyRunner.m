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

// The pending Python exception as text: its type, its message, then each frame (file:line in function), innermost last. Uses only the C API, so it works even when the standard library cannot be imported.
static NSString *describe_exception(void) {
    PyObject *e = PyErr_GetRaisedException();
    if (!e) return @"Python 出错（没有异常信息）";
    NSMutableString *out = [NSMutableString string];
    PyObject *s = PyObject_Str(e); const char *msg = s ? PyUnicode_AsUTF8(s) : NULL;
    if (!msg) PyErr_Clear();
    [out appendFormat:@"%s: %s", Py_TYPE(e)->tp_name, msg ?: "?"];
    Py_XDECREF(s);
    PyObject *tb = PyException_GetTraceback(e);
    for (PyObject *t = tb; t && t != Py_None; ) {
        PyFrameObject *f = ((PyTracebackObject *)t)->tb_frame;
        PyCodeObject *c = f ? PyFrame_GetCode(f) : NULL;
        if (c) {
            PyObject *fn = PyObject_GetAttrString((PyObject *)c, "co_filename"), *nm = PyObject_GetAttrString((PyObject *)c, "co_name");
            const char *fs = fn ? PyUnicode_AsUTF8(fn) : NULL, *ns = nm ? PyUnicode_AsUTF8(nm) : NULL;
            if (!fs || !ns) PyErr_Clear();
            [out appendFormat:@"\n  %s:%d in %s", fs ?: "?", ((PyTracebackObject *)t)->tb_lineno, ns ?: "?"];
            Py_XDECREF(fn); Py_XDECREF(nm); Py_DECREF(c);
        }
        t = (PyObject *)((PyTracebackObject *)t)->tb_next;
    }
    Py_XDECREF(tb);
    PyObject *cause = PyException_GetCause(e);
    if (!cause) cause = PyException_GetContext(e);
    if (cause) {
        PyObject *cs = PyObject_Str(cause); const char *cm = cs ? PyUnicode_AsUTF8(cs) : NULL;
        if (!cm) PyErr_Clear();
        [out appendFormat:@"\n起因 %s: %s", Py_TYPE(cause)->tp_name, cm ?: "?"];
        Py_XDECREF(cs); Py_DECREF(cause);
    }
    Py_DECREF(e);
    PyErr_Clear();
    return out;
}

void nxr_run(NSString *bundle, NSString *job, void (^done)(int rc, NSString *err)) {
    NSThread *t = [[NSThread alloc] initWithBlock:^{
        NSString *err = nil; int rc = 0;
        if (!g_ready) { err = start_python(bundle); g_ready = err == nil; }
        if (g_ready) {
            setenv("NXAPP_JOB", job.UTF8String, 1);
            PyGILState_STATE g = PyGILState_Ensure();
            // Run the conversion; an exception that escapes (even one raised before any Python module could be imported) is described here in C, frame by frame, and handed to the app
            PyObject *m = PyImport_AddModule("__main__"), *gl = m ? PyModule_GetDict(m) : NULL;
            // The job path goes in as a variable: os.environ is a copy made when Python started, so a setenv after that is not seen
            PyObject *jp = PyUnicode_FromString(job.UTF8String);
            int ok = gl && jp && PyDict_SetItemString(gl, "_nxapp_job", jp) == 0;
            Py_XDECREF(jp);
            PyObject *r = ok ? PyRun_String("import os, nxios.app\nos.environ['NXAPP_JOB'] = _nxapp_job\nnxios.app.run(_nxapp_job)\n", Py_file_input, gl, gl) : NULL;
            if (r) { Py_DECREF(r); rc = 0; }
            else { rc = -1; err = describe_exception(); }
            PyGILState_Release(g);
        } else rc = -1;
        dispatch_async(dispatch_get_main_queue(), ^{ done(rc, err); });
    }];
    t.stackSize = 16 << 20;
    t.qualityOfService = NSQualityOfServiceUserInitiated;
    [t start];
}
