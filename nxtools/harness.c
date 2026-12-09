/* 在云端 Mac 上测试库能用：./harness <xlate|extract> 参数... */
#include <dlfcn.h>
#include <stdio.h>
#include <string.h>
int main(int argc, char **argv) {
    void *h = dlopen(argv[1], RTLD_NOW);
    if (!h) { fprintf(stderr, "dlopen: %s\n", dlerror()); return 2; }
    int (*f)(int, char **) = dlsym(h, strcmp(argv[2], "xlate") == 0 ? "dmsh_xlate_main" : "nx_extract_main");
    if (!f) { fprintf(stderr, "dlsym failed\n"); return 2; }
    return f(argc - 2, argv + 2);
}