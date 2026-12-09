// LD_PRELOAD shim for testing: open("/dev/ttyACMn") opens $FAKE_TEENSY_DIR/ttyACMn
// instead, so a test robot_driver never touches the real Teensy.
#define _GNU_SOURCE
#include <dlfcn.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static const char* redirect(const char* path, char* buf, size_t n) {
    const char* dir = getenv("FAKE_TEENSY_DIR");
    if (dir && strncmp(path, "/dev/ttyACM", 11) == 0) {
        snprintf(buf, n, "%s/%s", dir, path + 5);
        return buf;
    }
    return path;
}

#define WRAP(name)                                                        \
    int name(const char* path, int flags, ...) {                          \
        static int (*real)(const char*, int, ...) = 0;                    \
        if (!real) real = (int (*)(const char*, int, ...))dlsym(RTLD_NEXT, #name); \
        mode_t mode = 0;                                                  \
        if (flags & O_CREAT) { va_list ap; va_start(ap, flags); mode = va_arg(ap, int); va_end(ap); } \
        char buf[512];                                                    \
        return real(redirect(path, buf, sizeof buf), flags, mode);        \
    }
WRAP(open)
WRAP(open64)
