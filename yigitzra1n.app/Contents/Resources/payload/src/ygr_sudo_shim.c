#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <poll.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <termios.h>
#include <unistd.h>
#include <util.h>

#include "ygr_sudo_proto.h"

extern char **environ;

static volatile sig_atomic_t g_pending_sig = 0;
static volatile sig_atomic_t g_winch_pending = 0;

static void on_forward_sig(int sig) {
    g_pending_sig = sig;
}

static void on_winch_sig(int sig) {
    (void)sig;
    g_winch_pending = 1;
}

static void zero_buf(void *ptr, size_t len) {
    if (ptr && len > 0) {
        memset_s(ptr, len, 0, len);
    }
}

static int write_all(int fd, const void *buf, size_t len) {
    const uint8_t *p = (const uint8_t *)buf;
    size_t off = 0;
    while (off < len) {
        ssize_t w = write(fd, p + off, len - off);
        if (w < 0) {
            if (errno == EINTR) continue;
            return -1;
        }
        if (w == 0) return -1;
        off += (size_t)w;
    }
    return 0;
}

static int read_all(int fd, void *buf, size_t len) {
    uint8_t *p = (uint8_t *)buf;
    size_t off = 0;
    while (off < len) {
        ssize_t r = read(fd, p + off, len - off);
        if (r < 0) {
            if (errno == EINTR) continue;
            return -1;
        }
        if (r == 0) return -1;
        off += (size_t)r;
    }
    return 0;
}

static int send_str(int fd, const char *s) {
    const char *p = s ? s : "";
    uint32_t slen = (uint32_t)strlen(p);
    if (slen > YGRS_MAX_STR) slen = YGRS_MAX_STR;
    if (write_all(fd, &slen, sizeof(slen)) != 0) return -1;
    if (slen > 0 && write_all(fd, p, slen) != 0) return -1;
    return 0;
}

static int send_str_vec(int fd, char *const vec[], uint32_t count) {
    if (write_all(fd, &count, sizeof(count)) != 0) return -1;
    for (uint32_t i = 0; i < count; i++) {
        if (send_str(fd, vec[i]) != 0) return -1;
    }
    return 0;
}

static int read_password_from_fd(int in_fd, char *buf, size_t cap) {
    size_t n = 0;
    while (n + 1 < cap) {
        char ch = 0;
        ssize_t r = read(in_fd, &ch, 1);
        if (r < 0) {
            if (errno == EINTR) return -2;
            return -1;
        }
        if (r == 0) {
            if (n == 0) return -1;
            break;
        }
        if (ch == '\r') continue;
        if (ch == '\n') break;
        buf[n++] = ch;
    }
    buf[n] = '\0';
    return (int)n;
}

static int read_password(const char *prompt, int from_stdin, char *buf, size_t cap) {
    if (from_stdin) {
        if (prompt && prompt[0]) {
            (void)write(STDERR_FILENO, prompt, strlen(prompt));
        }
        return read_password_from_fd(STDIN_FILENO, buf, cap);
    }

    int tty_fd = open("/dev/tty", O_RDWR);
    int opened_tty = 1;
    if (tty_fd < 0) {
        if (!isatty(STDIN_FILENO)) {
            return -3;
        }
        tty_fd = STDIN_FILENO;
        opened_tty = 0;
    }

    struct termios oldt, newt;
    int have_tc = (tcgetattr(tty_fd, &oldt) == 0);
    if (have_tc) {
        newt = oldt;
        newt.c_lflag &= ~(tcflag_t)(ECHO | ECHONL);
        newt.c_lflag |= ECHONL;
        tcsetattr(tty_fd, TCSAFLUSH, &newt);
    }

    int out_fd = opened_tty ? tty_fd : STDERR_FILENO;
    if (prompt && prompt[0]) {
        (void)write(out_fd, prompt, strlen(prompt));
    }

    int rc = read_password_from_fd(tty_fd, buf, cap);

    if (have_tc) {
        tcsetattr(tty_fd, TCSAFLUSH, &oldt);
    }
    (void)write(out_fd, "\n", 1);
    if (opened_tty) close(tty_fd);
    return rc;
}

static void print_usage(FILE *out) {
    fprintf(out,
        "usage: sudo -h | -k | -v | -V\n"
        "usage: sudo [-EnSsi] [-p prompt] [-u root] [command ...]\n");
}

int main(int argc, char **argv) {
    if (geteuid() == 0) {
        if (access("/var/jb/usr/bin/sudo.real", X_OK) == 0) {
            execv("/var/jb/usr/bin/sudo.real", argv);
        }
        if (access("/usr/local/procursus/usr/bin/sudo.real", X_OK) == 0) {
            execv("/usr/local/procursus/usr/bin/sudo.real", argv);
        }
        fprintf(stderr, "sudo: missing sudo.real binary\n");
        return 1;
    }

    uint32_t flags = 0;
    const char *prompt = "[sudo] password for root: ";
    const char *target_user = NULL;
    int idx = 1;

    while (idx < argc) {
        const char *arg = argv[idx];
        if (strcmp(arg, "--") == 0) {
            idx++;
            break;
        }
        if (strcmp(arg, "--help") == 0) {
            print_usage(stdout);
            return 0;
        }
        if (strcmp(arg, "--version") == 0) {
            puts("ygr-sudo 1.0.0 (yigitzra1n password-verified bridge)");
            return 0;
        }
        if (strcmp(arg, "--reset-timestamp") == 0) {
            flags |= YGRS_F_KILL_TS;
            idx++;
            continue;
        }
        if (strcmp(arg, "--validate") == 0) {
            flags |= YGRS_F_VALIDATE;
            idx++;
            continue;
        }
        if (strcmp(arg, "--non-interactive") == 0) {
            flags |= YGRS_F_NONINT;
            idx++;
            continue;
        }
        if (strcmp(arg, "--stdin") == 0) {
            flags |= YGRS_F_STDIN_PW;
            idx++;
            continue;
        }
        if (strcmp(arg, "--shell") == 0) {
            flags |= YGRS_F_SHELL;
            idx++;
            continue;
        }
        if (strcmp(arg, "--login") == 0) {
            flags |= YGRS_F_LOGIN;
            idx++;
            continue;
        }
        if (strcmp(arg, "--preserve-env") == 0) {
            flags |= YGRS_F_PRESERVE_ENV;
            idx++;
            continue;
        }
        if (strncmp(arg, "--user=", 7) == 0) {
            target_user = arg + 7;
            idx++;
            continue;
        }
        if (arg[0] != '-' || arg[1] == '\0') {
            break;
        }

        const char *p = arg + 1;
        while (*p) {
            char c = *p++;
            if (c == 'h') {
                print_usage(stdout);
                return 0;
            } else if (c == 'V') {
                puts("ygr-sudo 1.0.0 (yigitzra1n password-verified bridge)");
                return 0;
            } else if (c == 'k') {
                flags |= YGRS_F_KILL_TS;
            } else if (c == 'v') {
                flags |= YGRS_F_VALIDATE;
            } else if (c == 'n') {
                flags |= YGRS_F_NONINT;
            } else if (c == 'S') {
                flags |= YGRS_F_STDIN_PW;
            } else if (c == 's') {
                flags |= YGRS_F_SHELL;
            } else if (c == 'i') {
                flags |= YGRS_F_LOGIN;
            } else if (c == 'E') {
                flags |= YGRS_F_PRESERVE_ENV;
            } else if (c == 'u') {
                if (*p) {
                    target_user = p;
                    p = "";
                } else if (idx + 1 < argc) {
                    target_user = argv[++idx];
                } else {
                    fprintf(stderr, "sudo: option requires an argument -- u\n");
                    return 1;
                }
            } else if (c == 'p') {
                if (*p) {
                    prompt = p;
                    p = "";
                } else if (idx + 1 < argc) {
                    prompt = argv[++idx];
                } else {
                    fprintf(stderr, "sudo: option requires an argument -- p\n");
                    return 1;
                }
            } else {
                fprintf(stderr, "sudo: unsupported option -- %c\n", c);
                print_usage(stderr);
                return 1;
            }
        }
        idx++;
    }

    if (target_user && strcmp(target_user, "root") != 0 && strcmp(target_user, "0") != 0) {
        fprintf(stderr, "sudo: only root target is supported by ygr-sudo\n");
        return 1;
    }

    int rem_argc = argc - idx;
    char **cmd_argv = &argv[idx];
    char *su_cmd_argv[2] = { NULL, NULL };

    if (rem_argc >= 1 && (flags & (YGRS_F_SHELL | YGRS_F_LOGIN)) == 0 && !target_user) {
        const char *slash = strrchr(cmd_argv[0], '/');
        const char *base = slash ? slash + 1 : cmd_argv[0];
        if (strcmp(base, "su") == 0) {
            int su_login = 0;
            int su_bad = 0;
            const char *su_user = NULL;
            const char *su_cmd = NULL;
            for (int j = 1; j < rem_argc; j++) {
                const char *a = cmd_argv[j];
                if (strcmp(a, "-") == 0 || strcmp(a, "-l") == 0) {
                    su_login = 1;
                } else if (strcmp(a, "-c") == 0 && j + 1 < rem_argc) {
                    su_cmd = cmd_argv[++j];
                } else if (strcmp(a, "-m") == 0 || strcmp(a, "-p") == 0) {
                    flags |= YGRS_F_PRESERVE_ENV;
                } else if (a[0] == '-') {
                    su_bad = 1;
                    break;
                } else if (!su_user) {
                    su_user = a;
                } else {
                    su_bad = 1;
                    break;
                }
            }
            if (!su_bad && (!su_user || strcmp(su_user, "root") == 0)) {
                flags |= su_login ? YGRS_F_LOGIN : YGRS_F_SHELL;
                if (su_cmd) {
                    su_cmd_argv[0] = (char *)su_cmd;
                    cmd_argv = su_cmd_argv;
                    rem_argc = 1;
                } else {
                    rem_argc = 0;
                }
            }
        }
    }

    if (rem_argc == 0 && (flags & (YGRS_F_KILL_TS | YGRS_F_VALIDATE | YGRS_F_SHELL | YGRS_F_LOGIN)) == 0) {
        print_usage(stderr);
        return 1;
    }
    if ((flags & YGRS_F_KILL_TS) && rem_argc == 0 && (flags & (YGRS_F_VALIDATE | YGRS_F_SHELL | YGRS_F_LOGIN)) == 0) {
        flags |= YGRS_F_KILL_TS;
    }

    int use_pty = 0;
    int pty_master = -1;
    int pty_slave = -1;
    if ((flags & (YGRS_F_STDIN_PW | YGRS_F_KILL_TS | YGRS_F_VALIDATE)) == 0 &&
        isatty(STDIN_FILENO) && isatty(STDOUT_FILENO) && isatty(STDERR_FILENO)) {
        struct winsize ws;
        memset(&ws, 0, sizeof(ws));
        struct winsize *wsp = (ioctl(STDIN_FILENO, TIOCGWINSZ, &ws) == 0) ? &ws : NULL;
        if (openpty(&pty_master, &pty_slave, NULL, NULL, wsp) == 0) {
            use_pty = 1;
            flags |= YGRS_F_USE_PTY;
        }
    }

    int sock = socket(AF_UNIX, SOCK_STREAM, 0);
    if (sock < 0) {
        fprintf(stderr, "sudo: failed to create socket (%s)\n", strerror(errno));
        if (pty_master >= 0) close(pty_master);
        if (pty_slave >= 0) close(pty_slave);
        return 1;
    }

    struct sockaddr_un addr;
    memset(&addr, 0, sizeof(addr));
    addr.sun_family = AF_UNIX;
    snprintf(addr.sun_path, sizeof(addr.sun_path), "%s", YGRS_SOCK_PATH);
    if (connect(sock, (struct sockaddr *)&addr, sizeof(addr)) != 0) {
        fprintf(stderr, "sudo: yigitzra1n root helper daemon is not running (%s)\n", strerror(errno));
        close(sock);
        if (pty_master >= 0) close(pty_master);
        if (pty_slave >= 0) close(pty_slave);
        return 1;
    }

    int pass_fds[YGRS_MAX_FDS];
    struct ygrs_header hdr;
    memset(&hdr, 0, sizeof(hdr));
    hdr.magic = YGRS_MAGIC;
    hdr.version = YGRS_VERSION;
    hdr.flags = flags;
    hdr.fd_count = 0;

    if (use_pty) {
        pass_fds[0] = pty_slave;
        hdr.target_fds[0] = 0;
        hdr.fd_count = 1;
    } else {
        for (int fd = 0; fd <= STDERR_FILENO && hdr.fd_count < YGRS_MAX_FDS; fd++) {
            if (fcntl(fd, F_GETFD) == -1) continue;
            pass_fds[hdr.fd_count] = fd;
            hdr.target_fds[hdr.fd_count] = (int32_t)fd;
            hdr.fd_count++;
        }
    }

    struct iovec iov = { .iov_base = &hdr, .iov_len = sizeof(hdr) };
    union {
        struct cmsghdr cm;
        char buf[CMSG_SPACE(sizeof(int) * YGRS_MAX_FDS)];
    } cmsg_u;
    memset(&cmsg_u, 0, sizeof(cmsg_u));

    struct msghdr msg;
    memset(&msg, 0, sizeof(msg));
    msg.msg_iov = &iov;
    msg.msg_iovlen = 1;
    if (hdr.fd_count > 0) {
        msg.msg_control = cmsg_u.buf;
        msg.msg_controllen = (socklen_t)CMSG_SPACE(sizeof(int) * hdr.fd_count);
        struct cmsghdr *cm = CMSG_FIRSTHDR(&msg);
        cm->cmsg_level = SOL_SOCKET;
        cm->cmsg_type = SCM_RIGHTS;
        cm->cmsg_len = (socklen_t)CMSG_LEN(sizeof(int) * hdr.fd_count);
        memcpy(CMSG_DATA(cm), pass_fds, sizeof(int) * hdr.fd_count);
    }

    if (sendmsg(sock, &msg, 0) < 0) {
        fprintf(stderr, "sudo: failed to send request (%s)\n", strerror(errno));
        close(sock);
        if (pty_master >= 0) close(pty_master);
        if (pty_slave >= 0) close(pty_slave);
        return 1;
    }
    if (pty_slave >= 0) {
        close(pty_slave);
        pty_slave = -1;
    }

    char cwd[PATH_MAX];
    if (!getcwd(cwd, sizeof(cwd))) {
        snprintf(cwd, sizeof(cwd), "/");
    }
    if (send_str(sock, cwd) != 0) {
        fprintf(stderr, "sudo: failed to send working directory\n");
        close(sock);
        if (pty_master >= 0) close(pty_master);
        return 1;
    }

    uint32_t send_argc = (rem_argc > 0) ? (uint32_t)rem_argc : 0;
    if (send_argc > YGRS_MAX_ARGS) send_argc = YGRS_MAX_ARGS;
    if (send_str_vec(sock, cmd_argv, send_argc) != 0) {
        fprintf(stderr, "sudo: failed to send arguments\n");
        close(sock);
        if (pty_master >= 0) close(pty_master);
        return 1;
    }

    uint32_t envc = 0;
    if (environ) {
        while (environ[envc] != NULL && envc < YGRS_MAX_ENV) envc++;
    }
    if (send_str_vec(sock, environ, envc) != 0) {
        fprintf(stderr, "sudo: failed to send environment\n");
        close(sock);
        return 1;
    }

    uint8_t status = YGRS_STATUS_ERROR;
    if (read_all(sock, &status, 1) != 0) {
        fprintf(stderr, "sudo: active yigitzra1n root helper is outdated; run /usr/local/libexec/ios16_sshd_launcher --gmr-daemon as root or update via yigitzra1n.app\n");
        close(sock);
        return 1;
    }

    while (status == YGRS_STATUS_NEED_PASS) {
        if (flags & YGRS_F_NONINT) {
            fprintf(stderr, "sudo: a password is required\n");
            close(sock);
            return 1;
        }
        char pw[YGRS_MAX_PW];
        int prc = read_password(prompt, (flags & YGRS_F_STDIN_PW) != 0, pw, sizeof(pw));
        if (prc == -3) {
            zero_buf(pw, sizeof(pw));
            fprintf(stderr, "sudo: a terminal is required to read the password; either use -S or run inside a terminal\n");
            close(sock);
            return 1;
        }
        if (prc < 0) {
            zero_buf(pw, sizeof(pw));
            close(sock);
            return 1;
        }
        uint32_t pw_len = (uint32_t)prc;
        int werr = (write_all(sock, &pw_len, sizeof(pw_len)) != 0 ||
                    (pw_len > 0 && write_all(sock, pw, pw_len) != 0));
        zero_buf(pw, sizeof(pw));
        if (werr) {
            fprintf(stderr, "sudo: connection closed while verifying password\n");
            close(sock);
            return 1;
        }
        if (read_all(sock, &status, 1) != 0) {
            fprintf(stderr, "sudo: lost connection to root helper\n");
            close(sock);
            return 1;
        }
        if (status == YGRS_STATUS_BAD_PASS) {
            fprintf(stderr, "Sorry, try again.\n");
            if (read_all(sock, &status, 1) != 0) {
                fprintf(stderr, "sudo: 3 incorrect password attempts\n");
                close(sock);
                return 1;
            }
            if (status == YGRS_STATUS_ERROR) {
                fprintf(stderr, "sudo: 3 incorrect password attempts\n");
                close(sock);
                return 1;
            }
        }
    }

    if (status == YGRS_STATUS_LOCKED) {
        fprintf(stderr, "sudo: too many failed password attempts; please wait 60 seconds\n");
        close(sock);
        return 1;
    }
    if (status == YGRS_STATUS_NO_HASH) {
        fprintf(stderr, "sudo: root password hash is missing or locked\n");
        close(sock);
        return 1;
    }
    if (status == YGRS_STATUS_DONE) {
        int32_t rc = 0;
        if (read_all(sock, &rc, sizeof(rc)) != 0) rc = 1;
        close(sock);
        return (int)rc;
    }
    if (status != YGRS_STATUS_OK) {
        fprintf(stderr, "sudo: authentication failed\n");
        close(sock);
        return 1;
    }

    struct sigaction sa;
    memset(&sa, 0, sizeof(sa));
    sa.sa_handler = on_forward_sig;
    sigemptyset(&sa.sa_mask);
    sa.sa_flags = 0;
    sigaction(SIGHUP, &sa, NULL);
    sigaction(SIGTERM, &sa, NULL);

    uint8_t rc_buf[4];
    size_t rc_got = 0;

    if (use_pty && pty_master >= 0) {
        struct termios saved_term;
        int have_saved = (tcgetattr(STDIN_FILENO, &saved_term) == 0);
        if (have_saved) {
            struct termios raw = saved_term;
            cfmakeraw(&raw);
            tcsetattr(STDIN_FILENO, TCSAFLUSH, &raw);
        }

        struct sigaction saw;
        memset(&saw, 0, sizeof(saw));
        saw.sa_handler = on_winch_sig;
        sigemptyset(&saw.sa_mask);
        saw.sa_flags = 0;
        sigaction(SIGWINCH, &saw, NULL);

        int stdin_open = 1;
        int master_open = 1;
        char io_buf[4096];

        while (rc_got < sizeof(rc_buf)) {
            if (g_pending_sig != 0) {
                int s = (int)g_pending_sig;
                g_pending_sig = 0;
                char ch = (s == SIGHUP) ? 'H' : 'T';
                (void)write(sock, &ch, 1);
            }
            if (g_winch_pending) {
                g_winch_pending = 0;
                struct winsize ws;
                if (ioctl(STDIN_FILENO, TIOCGWINSZ, &ws) == 0) {
                    ioctl(pty_master, TIOCSWINSZ, &ws);
                }
            }
            struct pollfd pfds[3];
            pfds[0].fd = stdin_open ? STDIN_FILENO : -1;
            pfds[0].events = POLLIN;
            pfds[0].revents = 0;
            pfds[1].fd = master_open ? pty_master : -1;
            pfds[1].events = POLLIN;
            pfds[1].revents = 0;
            pfds[2].fd = sock;
            pfds[2].events = POLLIN;
            pfds[2].revents = 0;

            int pr = poll(pfds, 3, 200);
            if (pr < 0) {
                if (errno == EINTR) continue;
                break;
            }
            if (pr == 0) continue;

            if (stdin_open && (pfds[0].revents & POLLIN)) {
                ssize_t r = read(STDIN_FILENO, io_buf, sizeof(io_buf));
                if (r > 0) {
                    (void)write_all(pty_master, io_buf, (size_t)r);
                } else if (r == 0 || (r < 0 && errno != EINTR && errno != EAGAIN)) {
                    stdin_open = 0;
                }
            } else if (stdin_open && (pfds[0].revents & (POLLHUP | POLLERR | POLLNVAL))) {
                stdin_open = 0;
            }

            if (master_open && (pfds[1].revents & POLLIN)) {
                ssize_t r = read(pty_master, io_buf, sizeof(io_buf));
                if (r > 0) {
                    (void)write_all(STDOUT_FILENO, io_buf, (size_t)r);
                } else if (r == 0 || (r < 0 && errno != EINTR && errno != EAGAIN)) {
                    master_open = 0;
                }
            } else if (master_open && (pfds[1].revents & (POLLHUP | POLLERR | POLLNVAL))) {
                master_open = 0;
            }

            if (pfds[2].revents & POLLIN) {
                ssize_t r = read(sock, rc_buf + rc_got, sizeof(rc_buf) - rc_got);
                if (r > 0) {
                    rc_got += (size_t)r;
                } else if (r == 0 || (r < 0 && errno != EINTR && errno != EAGAIN)) {
                    break;
                }
            } else if (pfds[2].revents & (POLLHUP | POLLERR | POLLNVAL)) {
                break;
            }
        }

        if (master_open) {
            for (int k = 0; k < 5; k++) {
                struct pollfd dp = { .fd = pty_master, .events = POLLIN, .revents = 0 };
                if (poll(&dp, 1, 20) <= 0 || !(dp.revents & POLLIN)) break;
                ssize_t r = read(pty_master, io_buf, sizeof(io_buf));
                if (r <= 0) break;
                (void)write_all(STDOUT_FILENO, io_buf, (size_t)r);
            }
        }
        if (have_saved) {
            tcsetattr(STDIN_FILENO, TCSAFLUSH, &saved_term);
        }
        close(pty_master);
    } else {
        sigaction(SIGINT, &sa, NULL);
        sigaction(SIGQUIT, &sa, NULL);
        while (rc_got < sizeof(rc_buf)) {
            if (g_pending_sig != 0) {
                int s = (int)g_pending_sig;
                g_pending_sig = 0;
                char ch = 'T';
                if (s == SIGINT) ch = 'I';
                else if (s == SIGQUIT) ch = 'Q';
                else if (s == SIGHUP) ch = 'H';
                (void)write(sock, &ch, 1);
            }
            struct pollfd pfd;
            pfd.fd = sock;
            pfd.events = POLLIN;
            pfd.revents = 0;
            int pr = poll(&pfd, 1, 200);
            if (pr < 0) {
                if (errno == EINTR) continue;
                break;
            }
            if (pr == 0) continue;
            ssize_t r = read(sock, rc_buf + rc_got, sizeof(rc_buf) - rc_got);
            if (r < 0) {
                if (errno == EINTR) continue;
                break;
            }
            if (r == 0) break;
            rc_got += (size_t)r;
        }
    }

    close(sock);
    if (rc_got != sizeof(rc_buf)) return 1;
    int32_t rc = 1;
    memcpy(&rc, rc_buf, sizeof(rc));
    return (int)rc;
}
