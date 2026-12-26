#ifndef YGR_SUDO_PROTO_H
#define YGR_SUDO_PROTO_H

#include <stdint.h>

#define YGRS_MAGIC          0x59475253U
#define YGRS_VERSION        1U
#define YGRS_SOCK_PATH      "/var/run/yigitzra1n_gmr.sock"
#define YGRS_TS_DIR         "/var/run/yigitzra1n_sudo_ts"
#define YGRS_LOCK_PATH      "/var/run/yigitzra1n_sudo_lock"

#define YGRS_MAX_FDS        3U
#define YGRS_MAX_ARGS       256U
#define YGRS_MAX_ENV        256U
#define YGRS_MAX_STR        65536U
#define YGRS_MAX_PW         512U
#define YGRS_MAX_ATTEMPTS   3U
#define YGRS_TS_TTL_SEC     300
#define YGRS_LOCK_WINDOW    60
#define YGRS_LOCK_THRESHOLD 5

#define YGRS_F_LOGIN        (1U << 0)
#define YGRS_F_SHELL        (1U << 1)
#define YGRS_F_NONINT       (1U << 2)
#define YGRS_F_VALIDATE     (1U << 3)
#define YGRS_F_KILL_TS      (1U << 4)
#define YGRS_F_PRESERVE_ENV (1U << 5)
#define YGRS_F_STDIN_PW     (1U << 6)
#define YGRS_F_USE_PTY      (1U << 7)

#define YGRS_STATUS_OK        0U
#define YGRS_STATUS_NEED_PASS 1U
#define YGRS_STATUS_BAD_PASS  2U
#define YGRS_STATUS_LOCKED    3U
#define YGRS_STATUS_NO_HASH   4U
#define YGRS_STATUS_DONE      5U
#define YGRS_STATUS_ERROR     6U

struct ygrs_header {
    uint32_t magic;
    uint32_t version;
    uint32_t flags;
    uint32_t fd_count;
    int32_t target_fds[YGRS_MAX_FDS];
};

#endif
