#include <errno.h>
#include <stdint.h>

extern int os_workgroup_interval_start(void *wg, uint64_t start, uint64_t deadline, void *data);
extern int os_workgroup_interval_update(void *wg, uint64_t deadline, void *data);
extern int os_workgroup_interval_finish(void *wg, void *data);

static int my_wg_start(void *wg, uint64_t start, uint64_t deadline, void *data) {
    int r = os_workgroup_interval_start(wg, start, deadline, data);
    return (r == EINVAL) ? 0 : r;
}

static int my_wg_update(void *wg, uint64_t deadline, void *data) {
    int r = os_workgroup_interval_update(wg, deadline, data);
    return (r == EINVAL) ? 0 : r;
}

static int my_wg_finish(void *wg, void *data) {
    int r = os_workgroup_interval_finish(wg, data);
    return (r == EINVAL) ? 0 : r;
}

typedef struct { const void *replacement; const void *original; } Interpose;
__attribute__((used, section("__DATA,__interpose")))
static const Interpose kInterposes[] = {
    { (const void *)my_wg_start, (const void *)os_workgroup_interval_start },
    { (const void *)my_wg_update, (const void *)os_workgroup_interval_update },
    { (const void *)my_wg_finish, (const void *)os_workgroup_interval_finish },
};
