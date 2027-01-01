#include <dirent.h>
#include <dlfcn.h>
#include <fcntl.h>
#include <signal.h>
#include <spawn.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

extern int fsctl(const char *path, unsigned long request, void *data, unsigned int options);
extern int reboot(int howto);

#define YGR_WORK_MNT  "/mnt9"
#define YGR_WORK_DIR  "/mnt9/ygr_work"
#define YGR_PROBE_DIR "/mnt1"
#define YGR_DATA_DIR  "/mnt2"
#define YGR_XART_DIR  "/mnt7"
#define YGR_ROOT_DIR  "/mnt8"
#define YGR_RUN_LOCK  "/private/var/ygr_split_active.lock"
#define YGR_CRYPTO_OP 0x80014a22UL

typedef struct {
    int log_fd;
    bool no_reboot;
    bool dup_vol;
    bool user_present;
    bool xart_up;
    bool sep_active;
    int files_ok;
    int dirs_ok;
    int files_skipped;
    int io_errs;
    char dev_data[32];
    char dev_xart[32];
    char dev_root[32];
    char out_dir[128];
    char trace[200];
    char summary[2048];
} ygr_split_state_t;

static char *const kEnv[] = {
    "PATH=/usr/bin:/bin:/usr/sbin:/sbin:/usr/local/bin",
    NULL,
};

static void append_summary(ygr_split_state_t *st, const char *line) {
    size_t n = strlen(st->summary);
    if (n + 2 < sizeof(st->summary)) {
        snprintf(st->summary + n, sizeof(st->summary) - n, "%s\n", line);
    }
}

static void emit_log(ygr_split_state_t *st, const char *msg) {
    static const char tag[] = "[ygr-split] ";
    (void)write(STDOUT_FILENO, tag, sizeof(tag) - 1);
    (void)write(STDOUT_FILENO, msg, strlen(msg));
    (void)write(STDOUT_FILENO, "\n", 1);
    if (st->log_fd >= 0) {
        (void)write(st->log_fd, msg, strlen(msg));
        (void)write(st->log_fd, "\n", 1);
    }
}

static bool path_exists(const char *path) {
    struct stat sb;
    return stat(path, &sb) == 0;
}

static void mkdirs(const char *path) {
    char tmp[1024];
    snprintf(tmp, sizeof(tmp), "%s", path);
    for (char *p = tmp + 1; *p; p++) {
        if (*p == '/') {
            *p = '\0';
            mkdir(tmp, 0755);
            *p = '/';
        }
    }
    mkdir(tmp, 0755);
}

static int copy_file_sync(const char *src, const char *dst) {
    int in_fd = open(src, O_RDONLY);
    if (in_fd < 0) return -1;
    int out_fd = open(dst, O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (out_fd < 0) {
        close(in_fd);
        return -1;
    }
    uint8_t buf[8192];
    int rc = 0;
    ssize_t r;
    while ((r = read(in_fd, buf, sizeof(buf))) > 0) {
        ssize_t off = 0;
        while (off < r) {
            ssize_t w = write(out_fd, buf + off, (size_t)(r - off));
            if (w <= 0) {
                rc = -1;
                break;
            }
            off += w;
        }
        if (rc != 0) break;
    }
    if (r < 0) rc = -1;
    if (rc == 0 && fsync(out_fd) != 0) rc = -1;
    if (close(out_fd) != 0) rc = -1;
    close(in_fd);
    return rc;
}

static int run_proc(ygr_split_state_t *st, char *const argv[], int limit_sec, const char *out_log) {
    char buf[512];
    int pos = snprintf(buf, sizeof(buf), ">");
    for (int i = 0; argv[i] && pos < (int)sizeof(buf) - 2; i++) {
        pos += snprintf(buf + pos, sizeof(buf) - (size_t)pos, " %s", argv[i]);
    }
    emit_log(st, buf);

    posix_spawn_file_actions_t fa;
    posix_spawn_file_actions_init(&fa);
    if (out_log) {
        posix_spawn_file_actions_addopen(&fa, STDOUT_FILENO, out_log, O_WRONLY | O_CREAT | O_APPEND, 0644);
        posix_spawn_file_actions_adddup2(&fa, STDOUT_FILENO, STDERR_FILENO);
    }

    pid_t pid = 0;
    int err = posix_spawn(&pid, argv[0], &fa, NULL, argv, kEnv);
    posix_spawn_file_actions_destroy(&fa);
    if (err != 0) {
        snprintf(buf, sizeof(buf), "  spawn_err=%d", err);
        emit_log(st, buf);
        return -1;
    }

    int ws = 0;
    for (int ticks = 0;; ticks++) {
        if (waitpid(pid, &ws, WNOHANG) == pid) break;
        if (limit_sec > 0 && ticks >= limit_sec * 4) {
            kill(pid, SIGKILL);
            waitpid(pid, &ws, 0);
            snprintf(buf, sizeof(buf), "  timeout=%ds", limit_sec);
            emit_log(st, buf);
            return -2;
        }
        usleep(250000);
    }
    int code = WIFEXITED(ws) ? WEXITSTATUS(ws) : (128 + WTERMSIG(ws));
    snprintf(buf, sizeof(buf), "  exit=%d", code);
    emit_log(st, buf);
    return code;
}

static int apfs_mount(ygr_split_state_t *st, const char *dev, const char *mnt, bool ro, bool root_opt, const char *log) {
    char *av[8];
    int n = 0;
    av[n++] = "/sbin/mount_apfs";
    if (root_opt) av[n++] = "-R";
    if (ro) {
        av[n++] = "-o";
        av[n++] = root_opt ? "rdonly" : "ro";
    }
    av[n++] = (char *)dev;
    av[n++] = (char *)mnt;
    av[n] = NULL;
    return run_proc(st, av, 60, log);
}

static int apfs_unmount(ygr_split_state_t *st, const char *mnt, bool force, const char *log) {
    char *av[4];
    int n = 0;
    av[n++] = "/sbin/umount";
    if (force) av[n++] = "-f";
    av[n++] = (char *)mnt;
    av[n] = NULL;
    return run_proc(st, av, 60, log);
}

static int sep_cmd(ygr_split_state_t *st, const char *arg, int limit_sec, const char *log) {
    char *av[] = { "/usr/libexec/seputil", (char *)arg, NULL };
    return run_proc(st, av, limit_sec, log);
}

static void trace_nvram(ygr_split_state_t *st, const char *tag) {
    if (st->no_reboot) return;
    size_t n = strlen(st->trace);
    snprintf(st->trace + n, sizeof(st->trace) - n, "%s%s", n ? "," : "", tag);
    char kv[240];
    snprintf(kv, sizeof(kv), "ygrsplit=%s", st->trace);
    char *a1[] = { "/usr/sbin/nvram", kv, NULL };
    char *a2[] = { "/usr/sbin/nvram", "auto-boot=true", NULL };
    char *a3[] = { "/usr/sbin/nvram", "IONVRAM-FORCESYNCNOW-PROPERTY=ygrsplit", NULL };
    run_proc(st, a1, 15, NULL);
    run_proc(st, a2, 15, NULL);
    run_proc(st, a3, 15, NULL);
}

static void copy_tree(ygr_split_state_t *st, const char *src, const char *dst, int depth) {
    DIR *dp = opendir(src);
    if (!dp) return;
    mkdir(dst, 0755);
    st->dirs_ok++;
    struct dirent *de;
    char sbuf[1024], dbuf[1024];
    while ((de = readdir(dp)) != NULL) {
        if (strcmp(de->d_name, ".") == 0 || strcmp(de->d_name, "..") == 0) continue;
        snprintf(sbuf, sizeof(sbuf), "%s/%s", src, de->d_name);
        snprintf(dbuf, sizeof(dbuf), "%s/%s", dst, de->d_name);
        if (de->d_type == DT_DIR) {
            if (depth < 12) copy_tree(st, sbuf, dbuf, depth + 1);
        } else if (de->d_type == DT_REG) {
            int fd = open(sbuf, O_RDONLY);
            if (fd < 0) {
                st->files_skipped++;
                continue;
            }
            close(fd);
            if (copy_file_sync(sbuf, dbuf) == 0) {
                st->files_ok++;
            } else {
                st->files_skipped++;
                st->io_errs++;
            }
        }
    }
    closedir(dp);
}

static void backup_device_state(ygr_split_state_t *st) {
    if (!st->out_dir[0]) return;
    char root_bak[256], src[1024], dst[1024], parent[1024];
    snprintf(root_bak, sizeof(root_bak), "%s/state_backup", st->out_dir);
    mkdirs(root_bak);

    static const char *const kDirs[] = {
        "keybags",
        "mobile/Library/FairPlay",
        "mobile/Library/Preferences",
        "root/Library/Lockdown",
        "root/Library/Preferences",
        "wireless/Library/Preferences",
        NULL,
    };
    for (int i = 0; kDirs[i]; i++) {
        snprintf(src, sizeof(src), YGR_DATA_DIR "/%s", kDirs[i]);
        snprintf(dst, sizeof(dst), "%s/%s", root_bak, kDirs[i]);
        snprintf(parent, sizeof(parent), "%s", dst);
        char *sl = strrchr(parent, '/');
        if (sl) {
            *sl = '\0';
            mkdirs(parent);
        }
        copy_tree(st, src, dst, 0);
    }

    DIR *sys = opendir(YGR_DATA_DIR "/containers/Data/System");
    if (sys) {
        static const char *const kSubs[] = { "Library/activation_records", "Library/internal", NULL };
        struct dirent *de;
        while ((de = readdir(sys)) != NULL) {
            if (de->d_name[0] == '.' || de->d_type != DT_DIR) continue;
            for (int k = 0; kSubs[k]; k++) {
                snprintf(src, sizeof(src), YGR_DATA_DIR "/containers/Data/System/%s/%s", de->d_name, kSubs[k]);
                DIR *chk = opendir(src);
                if (!chk) continue;
                closedir(chk);
                snprintf(dst, sizeof(dst), "%s/containers/Data/System/%s/%s", root_bak, de->d_name, kSubs[k]);
                snprintf(parent, sizeof(parent), "%s", dst);
                char *sl = strrchr(parent, '/');
                if (sl) {
                    *sl = '\0';
                    mkdirs(parent);
                }
                copy_tree(st, src, dst, 0);
            }
        }
        closedir(sys);
    }

    sync();
    char line[160];
    snprintf(line, sizeof(line), "backup: files=%d dirs=%d skipped=%d", st->files_ok, st->dirs_ok, st->files_skipped);
    emit_log(st, line);
    append_summary(st, line);
}

static bool is_apfs_slice(const char *name) {
    if (strncmp(name, "disk", 4) != 0) return false;
    const char *p = name + 4;
    if (strncmp(name, "disk0s1s", 8) == 0) {
        p = name + 8;
        if (*p < '0' || *p > '9') return false;
        while (*p >= '0' && *p <= '9') p++;
        return *p == '\0';
    }
    if (strncmp(name, "disk0", 5) == 0) return false;
    if (*p < '0' || *p > '9') return false;
    while (*p >= '0' && *p <= '9') p++;
    if (*p++ != 's') return false;
    if (*p < '0' || *p > '9') return false;
    while (*p >= '0' && *p <= '9') p++;
    return *p == '\0';
}

static void query_vol_name(ygr_split_state_t *st, const char *slice, char *out, size_t cap) {
    out[0] = '\0';
    char dev[48], tmp[96];
    for (int pass = 0; pass < 2 && !out[0]; pass++) {
        snprintf(dev, sizeof(dev), pass ? "/dev/%s" : "%s", slice);
        snprintf(tmp, sizeof(tmp), YGR_WORK_DIR "/vol_%s_%d.out", slice, pass);
        char *av[] = { "/System/Library/Filesystems/apfs.fs/apfs.util", "-p", dev, NULL };
        run_proc(st, av, 25, tmp);
        int fd = open(tmp, O_RDONLY);
        if (fd < 0) continue;
        ssize_t n = read(fd, out, cap - 1);
        close(fd);
        if (n <= 0) {
            out[0] = '\0';
            continue;
        }
        out[n] = '\0';
        for (ssize_t i = 0; i < n; i++) {
            if (out[i] == '\n' || out[i] == '\r') {
                out[i] = '\0';
                break;
            }
        }
        if (strncmp(out, "Usage", 5) == 0 || strncmp(out, "apfs.util", 9) == 0 || strlen(out) > 40) {
            out[0] = '\0';
        }
    }
}

static void discover_volumes(ygr_split_state_t *st) {
    char slices[40][32];
    char names[40][64];
    int count = 0;

    DIR *dp = opendir("/dev");
    if (dp) {
        struct dirent *de;
        while ((de = readdir(dp)) != NULL && count < 40) {
            if (is_apfs_slice(de->d_name)) {
                snprintf(slices[count++], sizeof(slices[0]), "%s", de->d_name);
            }
        }
        closedir(dp);
    }

    char line[256];
    for (int i = 0; i < count; i++) {
        query_vol_name(st, slices[i], names[i], sizeof(names[0]));
        snprintf(line, sizeof(line), "vol %s -> \"%s\"", slices[i], names[i]);
        emit_log(st, line);
        if (strcmp(names[i], "Data") == 0) {
            if (st->dev_data[0]) st->dup_vol = true;
            else snprintf(st->dev_data, sizeof(st->dev_data), "%s", slices[i]);
        } else if (strcmp(names[i], "xART") == 0) {
            if (st->dev_xart[0]) st->dup_vol = true;
            else snprintf(st->dev_xart, sizeof(st->dev_xart), "%s", slices[i]);
        } else if (strcmp(names[i], "YGRoot18") == 0 || strcmp(names[i], "YGRoot26") == 0) {
            if (st->dev_root[0]) st->dup_vol = true;
            else snprintf(st->dev_root, sizeof(st->dev_root), "%s", slices[i]);
        } else if (strcmp(names[i], "User") == 0) {
            st->user_present = true;
        }
    }

    for (int i = 0; i < count && !st->dev_root[0]; i++) {
        if (strcmp(slices[i], st->dev_data) == 0 || strcmp(slices[i], st->dev_xart) == 0) continue;
        size_t sl = strlen(slices[i]);
        if (sl >= 2 && slices[i][sl - 2] == 's' && slices[i][sl - 1] == '2') continue;
        if (strcmp(names[i], "Hardware") == 0 || strcmp(names[i], "Preboot") == 0 || strcmp(names[i], "Update") == 0) continue;
        char dev[48];
        snprintf(dev, sizeof(dev), "/dev/%s", slices[i]);
        if (apfs_mount(st, dev, YGR_PROBE_DIR, true, false, YGR_WORK_DIR "/subproc.log") != 0) continue;
        if (path_exists(YGR_PROBE_DIR "/yigitzra1n") || path_exists(YGR_PROBE_DIR "/var/yigitzra1n")) {
            snprintf(st->dev_root, sizeof(st->dev_root), "%s", slices[i]);
        }
        apfs_unmount(st, YGR_PROBE_DIR, false, YGR_WORK_DIR "/subproc.log");
    }

    snprintf(line, sizeof(line), "layout: data=%s xart=%s root=%s user=%d",
             st->dev_data[0] ? st->dev_data : "none",
             st->dev_xart[0] ? st->dev_xart : "none",
             st->dev_root[0] ? st->dev_root : "none",
             st->user_present ? 1 : 0);
    emit_log(st, line);
    append_summary(st, line);
    trace_nvram(st, line);
}

static void save_session_logs(ygr_split_state_t *st) {
    if (!st->out_dir[0]) return;
    if (st->log_fd >= 0) fsync(st->log_fd);
    static const char *const kFiles[] = {
        "split_session.log",
        "subproc.log",
        "apfs_mig_log.log",
        "apfs_mig_chk.log",
        "apfs_mig_stat.log",
        NULL,
    };
    for (int i = 0; kFiles[i]; i++) {
        char from[128], to[192];
        snprintf(from, sizeof(from), YGR_WORK_DIR "/%s", kFiles[i]);
        snprintf(to, sizeof(to), "%s/%s", st->out_dir, kFiles[i]);
        copy_file_sync(from, to);
    }
    sync();
}

static int commit_apfs_checkpoint(const char *container_blk, const char *container_raw) {
    void *h = dlopen("/System/Library/PrivateFrameworks/APFS.framework/APFS", RTLD_LAZY);
    if (!h) return -10;
    int (*fn)(const char *) = (int (*)(const char *))dlsym(h, "APFSContainerCommitTemporaryCheckpoint");
    if (!fn) return -11;
    int rc = fn(container_blk);
    if (rc != 0) rc = fn(container_raw);
    return rc;
}

int main(int argc, char **argv) {
    ygr_split_state_t st;
    memset(&st, 0, sizeof(st));
    st.log_fd = -1;

    for (int i = 1; i < argc; i++) {
        if (strcmp(argv[i], "noop") == 0) return 0;
        if (strcmp(argv[i], "--no-reboot") == 0) st.no_reboot = true;
    }

    if (!st.no_reboot) {
        int lfd = open(YGR_RUN_LOCK, O_WRONLY | O_CREAT | O_EXCL, 0644);
        if (lfd < 0 && path_exists(YGR_RUN_LOCK)) return 0;
        if (lfd >= 0) close(lfd);
    }

    int rc_final = 1;
    emit_log(&st, "yigitzra1n APFS volume split starting");
    char *tmpfs_av[] = { "/sbin/mount_tmpfs", "-s", "67108864", YGR_WORK_MNT, NULL };
    run_proc(&st, tmpfs_av, 20, NULL);
    mkdirs(YGR_WORK_DIR);
    st.log_fd = open(YGR_WORK_DIR "/split_session.log", O_WRONLY | O_CREAT | O_APPEND, 0644);
    trace_nvram(&st, "begin");

    for (int s = 0; s < 240 && !path_exists("/dev/disk1s1") && !path_exists("/dev/disk0s1s1"); s++) {
        sleep(1);
    }
    sleep(2);
    discover_volumes(&st);

    char data_dev[48], raw_data[48], root_dev[48], line[256];
    snprintf(data_dev, sizeof(data_dev), "/dev/%s", st.dev_data);
    snprintf(raw_data, sizeof(raw_data), "/dev/r%s", st.dev_data);
    snprintf(root_dev, sizeof(root_dev), "/dev/%s", st.dev_root);

    if (st.dev_root[0] && apfs_mount(&st, root_dev, YGR_ROOT_DIR, false, false, NULL) == 0) {
        mkdirs(YGR_ROOT_DIR "/yigitzra1n");
        for (int n = 0; n < 100; n++) {
            snprintf(st.out_dir, sizeof(st.out_dir), YGR_ROOT_DIR "/yigitzra1n/split-run-%02d", n);
            if (!path_exists(st.out_dir)) break;
        }
        mkdir(st.out_dir, 0755);
        save_session_logs(&st);
    }

    if (st.dup_vol || !st.dev_data[0] || !path_exists(data_dev)) {
        emit_log(&st, "ERROR: APFS Data volume missing or ambiguous");
        append_summary(&st, "ERROR: APFS Data volume missing or ambiguous");
        rc_final = 2;
        goto finish;
    }

    if (st.user_present) {
        emit_log(&st, "User volume already present, skipping split");
        append_summary(&st, "ALREADY SPLIT");
        rc_final = 0;
        goto finish;
    }

    int xr = -9, gl = -9, idp = -9;
    if (st.dev_xart[0]) {
        char xdev[48];
        snprintf(xdev, sizeof(xdev), "/dev/%s", st.dev_xart);
        xr = apfs_mount(&st, xdev, YGR_XART_DIR, false, false, YGR_WORK_DIR "/subproc.log");
        if (xr == 0) {
            st.xart_up = true;
            gl = sep_cmd(&st, "--gigalocker-init", 120, NULL);
            if (gl == 0) {
                idp = 0;
                st.sep_active = true;
            } else {
                char *idp_av[] = { "/usr/libexec/init_data_protection", NULL };
                idp = run_proc(&st, idp_av, 120, NULL);
                if (idp == 0) st.sep_active = true;
            }
        }
    }
    snprintf(line, sizeof(line), "sep_lock: xart=%d gl=%d idp=%d", xr, gl, idp);
    emit_log(&st, line);
    append_summary(&st, line);
    save_session_logs(&st);
    if (!st.sep_active) {
        emit_log(&st, "ERROR: SEP data protection init failed");
        rc_final = 3;
        goto finish;
    }

    {
        int mrc = apfs_mount(&st, data_dev, YGR_DATA_DIR, true, true, YGR_WORK_DIR "/subproc.log");
        snprintf(line, sizeof(line), "data_mount=%d", mrc);
        emit_log(&st, line);
        append_summary(&st, line);
        if (mrc != 0) {
            rc_final = 4;
            goto finish;
        }
        backup_device_state(&st);
        uint8_t h1 = 1, h4 = 4;
        int c1 = fsctl(YGR_DATA_DIR, YGR_CRYPTO_OP, &h1, 0);
        int c4 = fsctl(YGR_DATA_DIR, YGR_CRYPTO_OP, &h4, 0);
        snprintf(line, sizeof(line), "crypto_hint: 1->%d 4->%d", c1, c4);
        emit_log(&st, line);
        append_summary(&st, line);
        if (apfs_unmount(&st, YGR_DATA_DIR, false, YGR_WORK_DIR "/subproc.log") != 0) {
            if (apfs_unmount(&st, YGR_DATA_DIR, true, YGR_WORK_DIR "/subproc.log") != 0) {
                emit_log(&st, "ERROR: Data unmount failed, aborting split");
                append_summary(&st, "ABORT: data unmount failed");
                rc_final = 8;
                goto finish;
            }
        }
    }
    save_session_logs(&st);

    if (st.out_dir[0]) {
        if (apfs_unmount(&st, YGR_ROOT_DIR, false, NULL) != 0) {
            apfs_unmount(&st, YGR_ROOT_DIR, true, NULL);
        }
    }

    if (st.xart_up) {
        sep_cmd(&st, "--gigalocker-shutdown", 60, YGR_WORK_DIR "/subproc.log");
        st.sep_active = false;
        int urc = -1;
        for (int tries = 0; tries < 10 && urc != 0; tries++) {
            urc = apfs_unmount(&st, YGR_XART_DIR, false, NULL);
            if (urc != 0) {
                if (tries == 4) sep_cmd(&st, "--gigalocker-shutdown", 60, YGR_WORK_DIR "/subproc.log");
                sleep(3);
            }
        }
        if (urc == 0) st.xart_up = false;
        else {
            emit_log(&st, "ERROR: xART unmount failed, aborting split");
            append_summary(&st, "ABORT: xart unmount failed");
            rc_final = 8;
            goto finish;
        }
    }

    if (st.files_ok <= 0 || st.io_errs > 0) {
        emit_log(&st, "ERROR: State backup incomplete, aborting split");
        append_summary(&st, "ABORT: incomplete backup");
        rc_final = 5;
        goto finish;
    }

    {
        char *mig_av[] = {
            "/System/Library/Filesystems/apfs.fs/apfs_migrator",
            "-o", "createtmpcp",
            "-v",
            "-l", YGR_WORK_DIR "/apfs_mig_log.log",
            "-p", YGR_WORK_DIR "/apfs_mig_chk.log",
            "-m", YGR_WORK_DIR "/apfs_mig_stat.log",
            "-t", "3600",
            raw_data,
            NULL,
        };
        int mrc = run_proc(&st, mig_av, 3700, YGR_WORK_DIR "/subproc.log");
        snprintf(line, sizeof(line), "apfs_migrator=%d", mrc);
        emit_log(&st, line);
        append_summary(&st, line);
        trace_nvram(&st, mrc == 0 ? "mig_ok" : "mig_err");

        if (mrc == 0) {
            char c_blk[48], c_raw[48];
            const char *s = strrchr(st.dev_data, 's');
            int plen = s ? (int)(s - st.dev_data) : (int)strlen(st.dev_data);
            snprintf(c_blk, sizeof(c_blk), "/dev/%.*s", plen, st.dev_data);
            snprintf(c_raw, sizeof(c_raw), "/dev/r%.*s", plen, st.dev_data);
            int crc = commit_apfs_checkpoint(c_blk, c_raw);
            snprintf(line, sizeof(line), "checkpoint_commit=%d", crc);
            emit_log(&st, line);
            append_summary(&st, line);
            trace_nvram(&st, crc == 0 ? "commit_ok" : "commit_err");
            rc_final = (crc == 0) ? 0 : 7;
        } else {
            rc_final = 6;
        }
    }

    if (st.out_dir[0] && apfs_mount(&st, root_dev, YGR_ROOT_DIR, false, false, NULL) != 0) {
        st.out_dir[0] = '\0';
    }

finish:
    if (st.sep_active) sep_cmd(&st, "--gigalocker-shutdown", 60, YGR_WORK_DIR "/subproc.log");
    if (st.xart_up) apfs_unmount(&st, YGR_XART_DIR, false, NULL);
    save_session_logs(&st);
    if (st.out_dir[0]) apfs_unmount(&st, YGR_ROOT_DIR, false, NULL);
    sync();

    emit_log(&st, "--- yigitzra1n split summary ---");
    char *p = st.summary;
    while (*p) {
        char *nl = strchr(p, '\n');
        if (nl) *nl = '\0';
        emit_log(&st, p);
        if (!nl) break;
        p = nl + 1;
    }

    if (st.no_reboot) {
        snprintf(line, sizeof(line), "done (--no-reboot rc=%d)", rc_final);
        emit_log(&st, line);
        return rc_final;
    }
    emit_log(&st, "rebooting in 20s");
    sleep(20);
    sync();
    reboot(0);
    return rc_final;
}
