// spt-ios: unrar/build.sh puts `#include "spt_io.hpp"` into UnRAR's file.cpp, after its system headers, so that file's
// open / read / lseek / close come here first (spt_unrar.cpp). A name registered with spt_rar_vfile opens as a fake handle that is
// read through the converter's callback (the archive inside a cloud file); every other name is passed on to the real call.
#ifndef SPT_IO_HPP
#define SPT_IO_HPP
#include <sys/types.h>
extern "C" {
int spt_open(const char *name, int flags, ...);
ssize_t spt_read(int fd, void *buf, size_t n);
off_t spt_lseek(int fd, off_t off, int how);
int spt_close(int fd);
}
#define open spt_open
#define read spt_read
#define lseek spt_lseek
#define close spt_close
#endif
