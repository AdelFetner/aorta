/* The one thing about the process that aorta changes. */
#include <stdint.h>
#include <sys/resource.h>

/* Raises the limit on open files as far as the system lets us, and answers what it is. */
uint64_t aorta_sys_files(void) {
    struct rlimit r;
    if (getrlimit(RLIMIT_NOFILE, &r) != 0) return 256;
    if (r.rlim_cur < r.rlim_max) {
        struct rlimit all = {r.rlim_max, r.rlim_max};
        if (setrlimit(RLIMIT_NOFILE, &all) == 0) r = all;
    }
    return r.rlim_cur > 1 << 30 ? 1 << 30 : (uint64_t)r.rlim_cur;
}
