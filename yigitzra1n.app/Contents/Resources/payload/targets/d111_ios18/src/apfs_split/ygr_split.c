#include <dirent.h>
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
extern int APFSContainerCommitTemporaryCheckpoint(const char *container_dev);

#define YGR_TMPFS_MNT "/mnt9"
#define YGR_MNT_PROBE "/mnt1"
#define YGR_MNT_DATA  "/mnt2"
#define YGR_MNT_XART  "/mnt7"
#define YGR_MNT_ROOT  "/mnt8"
#define YGR_LOCK_PATH "/private/var/ygr_split.lock"
#define YGR_FSCTL_CRYPTO_HINT 0x80014a22UL

typedef struct {
    int log_fd;
    bool skip_reboot;
    bool layout_ambiguous;
    bool has_user_vol;
    bool xart_mounted;
    bool gigalocker_ready;
    int copied_files;
    int copied_dirs;
    int unread_files;
    int write_errors;
    char data_slice[32];
    char xart_slice[32];
    char root_slice[32];
    char persist_dir[128];
    char nv_trace[200];
    char report[2048];
} ygr_split_ctx_t;

static char *const kChildEnv[] = {
    "PATH=/usr/bin:/bin:/usr/sbin:/sbin:/usr/local/bin",
    NULL,
};

static void ctx_append_report(ygr_split_ctx_t *ctx, const char *text) {
    size_t used = strlen(ctx->report);
    if (used + 2 < sizeof(ctx->report)) {
        snprintf(ctx->report + used, sizeof(ctx->report) - used, "%s\n", text);
    }
}

static void ctx_log(ygr_split_ctx_t *ctx, const char *text) {
    static const char prefix[] = "[ygr-split] ";
    (void)write(STDOUT_FILENO, prefix, sizeof(prefix) - 1);
    (void)write(STDOUT_FILENO, text, strlen(text));
    (void)write(STDOUT_FILENO, "\n", 1);
    if (ctx->log_fd >= 0) {
        (void)write(ctx->log_fd, text, strlen(text));
        (void)write(ctx->log_fd, "\n", 1);
    }
}

static bool fs_exists(const char *path) {
    struct stat st;
    return stat(path, &st) == 0;
}

static void fs_mkdir_p(const char *path) {
    char scratch[1024];
    snprintf(scratch, sizeof(scratch), "%s", path);
    for (char *cursor = scratch + 1; *cursor != '\0'; cursor++) {
        if (*cursor == '/') {
            *cursor = '\0';
            mkdir(scratch, 0755);
            *cursor = '/';
        }
    }
    mkdir(scratch, 0755);
}

static int fs_copy_regular(const char *from_path, const char *to_path) {
    int src_fd = open(from_path, O_RDONLY);
    if (src_fd < 0) return -1;
    int dst_fd = open(to_path, O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (dst_fd < 0) {
        close(src_fd);
        return -1;
    }

    uint8_t io_buf[8192];
    int status = 0;
    ssize_t nread;
    while ((nread = read(src_fd, io_buf, sizeof(io_buf))) > 0) {
        ssize_t written = 0;
        while (written < nread) {
            ssize_t step = write(dst_fd, io_buf + written, (size_t)(nread - written));
            if (step <= 0) {
                status = -1;
                break;
            }
            written += step;
        }
        if (status != 0) break;
    }
    if (nread < 0) status = -1;
    if (status == 0 && fsync(dst_fd) != 0) status = -1;
    if (close(dst_fd) != 0) status = -1;
    close(src_fd);
    return status;
}

static int exec_tool(ygr_split_ctx_t *ctx, char *const argv[], int max_seconds, const char *capture_file) {
    char cmd_line[512];
    int pos = snprintf(cmd_line, sizeof(cmd_line), "$");
    for (int i = 0; argv[i] != NULL && pos < (int)sizeof(cmd_line) - 2; i++) {
        pos += snprintf(cmd_line + pos, sizeof(cmd_line) - (size_t)pos, " %s", argv[i]);
    }
    ctx_log(ctx, cmd_line);

    posix_spawn_file_actions_t actions;
    posix_spawn_file_actions_init(&actions);
    if (capture_file != NULL) {
        posix_spawn_file_actions_addopen(&actions, STDOUT_FILENO, capture_file, O_WRONLY | O_CREAT | O_APPEND, 0644);
        posix_spawn_file_actions_adddup2(&actions, STDOUT_FILENO, STDERR_FILENO);
    }

    pid_t child = 0;
    int err = posix_spawn(&child, argv[0], &actions, NULL, argv, kChildEnv);
    posix_spawn_file_actions_destroy(&actions);
    if (err != 0) {
        snprintf(cmd_line, sizeof(cmd_line), "  spawn err=%d", err);
        ctx_log(ctx, cmd_line);
        return -1;
    }

    int wstatus = 0;
    for (int poll_idx = 0;; poll_idx++) {
        pid_t done = waitpid(child, &wstatus, WNOHANG);
        if (done == child) break;
        if (max_seconds > 0 && poll_idx >= max_seconds * 4) {
            kill(child, SIGKILL);
            waitpid(child, &wstatus, 0);
            snprintf(cmd_line, sizeof(cmd_line), "  timeout (%ds)", max_seconds);
            ctx_log(ctx, cmd_line);
            return -2;
        }
        usleep(250000);
    }

    int code = WIFEXITED(wstatus) ? WEXITSTATUS(wstatus) : (128 + WTERMSIG(wstatus));
    snprintf(cmd_line, sizeof(cmd_line), "  rc=%d", code);
    ctx_log(ctx, cmd_line);
    return code;
}

static int mount_apfs_vol(ygr_split_ctx_t *ctx, const char *dev_path, const char *mnt_point, bool readonly, bool root_flag, const char *log_file) {
    char *argv[8];
    int n = 0;
    argv[n++] = "/sbin/mount_apfs";
    if (root_flag) argv[n++] = "-R";
    if (readonly) {
        argv[n++] = "-o";
        argv[n++] = root_flag ? "rdonly" : "ro";
    }
    argv[n++] = (char *)dev_path;
    argv[n++] = (char *)mnt_point;
    argv[n] = NULL;
    return exec_tool(ctx, argv, 60, log_file);
}

static int unmount_path(ygr_split_ctx_t *ctx, const char *mnt_point, bool force, const char *log_file) {
    char *argv[4];
    int n = 0;
    argv[n++] = "/sbin/umount";
    if (force) argv[n++] = "-f";
    argv[n++] = (char *)mnt_point;
    argv[n] = NULL;
    return exec_tool(ctx, argv, 60, log_file);
}

static int run_seputil_cmd(ygr_split_ctx_t *ctx, const char *flag, int timeout_sec, const char *log_file) {
    char *argv[] = { "/usr/libexec/seputil", (char *)flag, NULL };
    return exec_tool(ctx, argv, timeout_sec, log_file);
}

static void record_nvram_step(ygr_split_ctx_t *ctx, const char *tag) {
    if (ctx->skip_reboot) return;
    size_t len = strlen(ctx->nv_trace);
    snprintf(ctx->nv_trace + len, sizeof(ctx->nv_trace) - len, "%s%s", len ? "," : "", tag);
    char prop[240];
    snprintf(prop, sizeof(prop), "ygrsplit=%s", ctx->nv_trace);
    char *set_trace[] = { "/usr/sbin/nvram", prop, NULL };
    char *set_boot[] = { "/usr/sbin/nvram", "auto-boot=true", NULL };
    char *force_sync[] = { "/usr/sbin/nvram", "IONVRAM-FORCESYNCNOW-PROPERTY=ygrsplit", NULL };
    exec_tool(ctx, set_trace, 15, NULL);
    exec_tool(ctx, set_boot, 15, NULL);
    exec_tool(ctx, force_sync, 15, NULL);
}

static void mirror_directory(ygr_split_ctx_t *ctx, const char *src_root, const char *dst_root, int level) {
    DIR *dp = opendir(src_root);
    if (dp == NULL) return;
    mkdir(dst_root, 0755);
    ctx->copied_dirs++;

    struct dirent *entry;
    char child_src[1024];
    char child_dst[1024];
    while ((entry = readdir(dp)) != NULL) {
        if (strcmp(entry->d_name, ".") == 0 || strcmp(entry->d_name, "..") == 0) continue;
        snprintf(child_src, sizeof(child_src), "%s/%s", src_root, entry->d_name);
        snprintf(child_dst, sizeof(child_dst), "%s/%s", dst_root, entry->d_name);
        if (entry->d_type == DT_DIR) {
            if (level < 12) mirror_directory(ctx, child_src, child_dst, level + 1);
        } else if (entry->d_type == DT_REG) {
            int probe_fd = open(child_src, O_RDONLY);
            if (probe_fd < 0) {
                ctx->unread_files++;
                continue;
            }
            close(probe_fd);
            if (fs_copy_regular(child_src, child_dst) == 0) {
                ctx->copied_files++;
            } else {
                ctx->unread_files++;
                ctx->write_errors++;
            }
        }
    }
    closedir(dp);
}

static void snapshot_activation_files(ygr_split_ctx_t *ctx) {
    if (ctx->persist_dir[0] == '\0') return;

    char backup_root[256];
    char src_path[1024];
    char dst_path[1024];
    char parent_buf[1024];
    snprintf(backup_root, sizeof(backup_root), "%s/activation_backup", ctx->persist_dir);
    fs_mkdir_p(backup_root);

    static const char *const kPreserveDirs[] = {
        "root/Library/Lockdown",
        "wireless/Library/Preferences",
        "mobile/Library/FairPlay",
        "keybags",
        "mobile/Library/Preferences",
        "root/Library/Preferences",
        NULL,
    };
    for (int i = 0; kPreserveDirs[i] != NULL; i++) {
        snprintf(src_path, sizeof(src_path), YGR_MNT_DATA "/%s", kPreserveDirs[i]);
        snprintf(dst_path, sizeof(dst_path), "%s/%s", backup_root, kPreserveDirs[i]);
        snprintf(parent_buf, sizeof(parent_buf), "%s", dst_path);
        char *slash = strrchr(parent_buf, '/');
        if (slash != NULL) {
            *slash = '\0';
            fs_mkdir_p(parent_buf);
        }
        mirror_directory(ctx, src_path, dst_path, 0);
    }

    DIR *sys_dir = opendir(YGR_MNT_DATA "/containers/Data/System");
    if (sys_dir != NULL) {
        struct dirent *item;
        static const char *const kSubPaths[] = { "Library/activation_records", "Library/internal", NULL };
        while ((item = readdir(sys_dir)) != NULL) {
            if (item->d_name[0] == '.' || item->d_type != DT_DIR) continue;
            for (int k = 0; kSubPaths[k] != NULL; k++) {
                snprintf(src_path, sizeof(src_path), YGR_MNT_DATA "/containers/Data/System/%s/%s", item->d_name, kSubPaths[k]);
                DIR *check = opendir(src_path);
                if (check == NULL) continue;
                closedir(check);
                snprintf(dst_path, sizeof(dst_path), "%s/containers/Data/System/%s/%s", backup_root, item->d_name, kSubPaths[k]);
                snprintf(parent_buf, sizeof(parent_buf), "%s", dst_path);
                char *slash = strrchr(parent_buf, '/');
                if (slash != NULL) {
                    *slash = '\0';
                    fs_mkdir_p(parent_buf);
                }
                mirror_directory(ctx, src_path, dst_path, 0);
            }
        }
        closedir(sys_dir);
    }

    sync();
    char line[160];
    snprintf(line, sizeof(line), "backup: %d files, %d dirs, %d unreadable",
             ctx->copied_files, ctx->copied_dirs, ctx->unread_files);
    ctx_log(ctx, line);
    ctx_append_report(ctx, line);
}

static bool match_apfs_slice_name(const char *name) {
    if (strncmp(name, "disk", 4) != 0) return false;
    const char *cursor = name + 4;
    if (strncmp(name, "disk0s1s", 8) == 0) {
        cursor = name + 8;
        if (*cursor < '0' || *cursor > '9') return false;
        while (*cursor >= '0' && *cursor <= '9') cursor++;
        return *cursor == '\0';
    }
    if (strncmp(name, "disk0", 5) == 0) return false;
    if (*cursor < '0' || *cursor > '9') return false;
    while (*cursor >= '0' && *cursor <= '9') cursor++;
    if (*cursor++ != 's') return false;
    if (*cursor < '0' || *cursor > '9') return false;
    while (*cursor >= '0' && *cursor <= '9') cursor++;
    return *cursor == '\0';
}

static void read_apfs_vol_label(ygr_split_ctx_t *ctx, const char *slice_name, char *label_out, size_t label_cap) {
    label_out[0] = '\0';
    char dev_arg[48];
    char out_file[80];
    for (int mode = 0; mode < 2 && label_out[0] == '\0'; mode++) {
        snprintf(dev_arg, sizeof(dev_arg), mode ? "/dev/%s" : "%s", slice_name);
        snprintf(out_file, sizeof(out_file), YGR_TMPFS_MNT "/lbl_%s_%d.txt", slice_name, mode);
        char *util_argv[] = { "/System/Library/Filesystems/apfs.fs/apfs.util", "-p", dev_arg, NULL };
        exec_tool(ctx, util_argv, 25, out_file);
        int fd = open(out_file, O_RDONLY);
        if (fd < 0) continue;
        ssize_t got = read(fd, label_out, label_cap - 1);
        close(fd);
        if (got <= 0) {
            label_out[0] = '\0';
            continue;
        }
        label_out[got] = '\0';
        for (ssize_t idx = 0; idx < got; idx++) {
            if (label_out[idx] == '\n' || label_out[idx] == '\r') {
                label_out[idx] = '\0';
                break;
            }
        }
        if (strncmp(label_out, "Usage", 5) == 0 || strncmp(label_out, "apfs.util", 9) == 0 || strlen(label_out) > 40) {
            label_out[0] = '\0';
        }
    }
}

static void scan_apfs_layout(ygr_split_ctx_t *ctx) {
    char slice_list[40][32];
    char slice_labels[40][64];
    int slice_cnt = 0;

    DIR *dev_dp = opendir("/dev");
    if (dev_dp != NULL) {
        struct dirent *ent;
        while ((ent = readdir(dev_dp)) != NULL && slice_cnt < 40) {
            if (match_apfs_slice_name(ent->d_name)) {
                snprintf(slice_list[slice_cnt++], sizeof(slice_list[0]), "%s", ent->d_name);
            }
        }
        closedir(dev_dp);
    }

    char msg[256];
    for (int i = 0; i < slice_cnt; i++) {
        read_apfs_vol_label(ctx, slice_list[i], slice_labels[i], sizeof(slice_labels[0]));
        snprintf(msg, sizeof(msg), "slice %s = \"%s\"", slice_list[i], slice_labels[i]);
        ctx_log(ctx, msg);

        if (strcmp(slice_labels[i], "Data") == 0) {
            if (ctx->data_slice[0] != '\0') ctx->layout_ambiguous = true;
            else snprintf(ctx->data_slice, sizeof(ctx->data_slice), "%s", slice_list[i]);
        } else if (strcmp(slice_labels[i], "xART") == 0) {
            if (ctx->xart_slice[0] != '\0') ctx->layout_ambiguous = true;
            else snprintf(ctx->xart_slice, sizeof(ctx->xart_slice), "%s", slice_list[i]);
        } else if (strcmp(slice_labels[i], "YGRoot18") == 0) {
            if (ctx->root_slice[0] != '\0') ctx->layout_ambiguous = true;
            else snprintf(ctx->root_slice, sizeof(ctx->root_slice), "%s", slice_list[i]);
        } else if (strcmp(slice_labels[i], "User") == 0) {
            ctx->has_user_vol = true;
        }
    }

    for (int i = 0; i < slice_cnt && ctx->root_slice[0] == '\0'; i++) {
        if (strcmp(slice_list[i], ctx->data_slice) == 0 || strcmp(slice_list[i], ctx->xart_slice) == 0) continue;
        size_t slen = strlen(slice_list[i]);
        if (slen >= 2 && slice_list[i][slen - 2] == 's' && slice_list[i][slen - 1] == '2') continue;
        if (strcmp(slice_labels[i], "Hardware") == 0 || strcmp(slice_labels[i], "Preboot") == 0 || strcmp(slice_labels[i], "Update") == 0) continue;

        char dev_node[48];
        snprintf(dev_node, sizeof(dev_node), "/dev/%s", slice_list[i]);
        if (mount_apfs_vol(ctx, dev_node, YGR_MNT_PROBE, true, false, YGR_TMPFS_MNT "/probe_mnt.txt") != 0) continue;
        if (fs_exists(YGR_MNT_PROBE "/yigitzra1n") || fs_exists(YGR_MNT_PROBE "/var/yigitzra1n")) {
            snprintf(ctx->root_slice, sizeof(ctx->root_slice), "%s", slice_list[i]);
        }
        unmount_path(ctx, YGR_MNT_PROBE, false, YGR_TMPFS_MNT "/probe_mnt.txt");
    }

    snprintf(msg, sizeof(msg), "vols: data=%s xart=%s root=%s user=%d",
             ctx->data_slice[0] ? ctx->data_slice : "?",
             ctx->xart_slice[0] ? ctx->xart_slice : "?",
             ctx->root_slice[0] ? ctx->root_slice : "?",
             ctx->has_user_vol ? 1 : 0);
    ctx_log(ctx, msg);
    ctx_append_report(ctx, msg);
    record_nvram_step(ctx, msg);
}

static void flush_logs_to_root(ygr_split_ctx_t *ctx) {
    if (ctx->persist_dir[0] == '\0') return;
    if (ctx->log_fd >= 0) fsync(ctx->log_fd);
    static const char *const kLogFiles[] = {
        "ygr_split.log", "mount_data.txt", "migrator.log",
        "migrator_verify.log", "migrator_metrics.log", "migrator_stdout.txt",
        "gigalocker.txt", NULL,
    };
    for (int i = 0; kLogFiles[i] != NULL; i++) {
        char from[128];
        char to[192];
        snprintf(from, sizeof(from), YGR_TMPFS_MNT "/%s", kLogFiles[i]);
        snprintf(to, sizeof(to), "%s/%s", ctx->persist_dir, kLogFiles[i]);
        fs_copy_regular(from, to);
    }
    sync();
}

int main(int argc, char **argv) {
    ygr_split_ctx_t ctx;
    memset(&ctx, 0, sizeof(ctx));
    ctx.log_fd = -1;

    for (int i = 1; i < argc; i++) {
        if (strcmp(argv[i], "noop") == 0) return 0;
        if (strcmp(argv[i], "--no-reboot") == 0) ctx.skip_reboot = true;
    }

    if (!ctx.skip_reboot) {
        int lfd = open(YGR_LOCK_PATH, O_WRONLY | O_CREAT | O_EXCL, 0644);
        if (lfd < 0 && fs_exists(YGR_LOCK_PATH)) return 0;
        if (lfd >= 0) close(lfd);
    }

    int exit_code = 1;
    ctx_log(&ctx, "=== yigitzra1n v5: APFS Data + User Split ===");
    char *tmpfs_argv[] = { "/sbin/mount_tmpfs", "-s", "67108864", YGR_TMPFS_MNT, NULL };
    exec_tool(&ctx, tmpfs_argv, 20, NULL);
    ctx.log_fd = open(YGR_TMPFS_MNT "/ygr_split.log", O_WRONLY | O_CREAT | O_APPEND, 0644);
    record_nvram_step(&ctx, "start");

    for (int sec = 0; sec < 240 && !fs_exists("/dev/disk1s1") && !fs_exists("/dev/disk0s1s1"); sec++) {
        sleep(1);
    }
    sleep(2);
    scan_apfs_layout(&ctx);

    char data_dev[48], raw_data_dev[48], root_dev[48], line[256];
    snprintf(data_dev, sizeof(data_dev), "/dev/%s", ctx.data_slice);
    snprintf(raw_data_dev, sizeof(raw_data_dev), "/dev/r%s", ctx.data_slice);
    snprintf(root_dev, sizeof(root_dev), "/dev/%s", ctx.root_slice);

    if (ctx.root_slice[0] != '\0') {
        if (mount_apfs_vol(&ctx, root_dev, YGR_MNT_ROOT, false, false, NULL) == 0) {
            fs_mkdir_p(YGR_MNT_ROOT "/yigitzra1n");
            for (int idx = 0; idx < 100; idx++) {
                snprintf(ctx.persist_dir, sizeof(ctx.persist_dir), YGR_MNT_ROOT "/yigitzra1n/split-%02d", idx);
                if (!fs_exists(ctx.persist_dir)) break;
            }
            mkdir(ctx.persist_dir, 0755);
            flush_logs_to_root(&ctx);
        }
    }

    if (ctx.layout_ambiguous || ctx.data_slice[0] == '\0' || !fs_exists(data_dev)) {
        ctx_log(&ctx, "ERROR: Data/APFS volume layout missing or ambiguous");
        ctx_append_report(&ctx, "ERROR: Data/APFS volume layout missing or ambiguous");
        exit_code = 2;
        goto cleanup;
    }

    if (ctx.has_user_vol) {
        ctx_log(&ctx, "User volume already exists — skipping split.");
        ctx_append_report(&ctx, "ALREADY SPLIT (User volume exists)");
        exit_code = 0;
        goto cleanup;
    }

    int xart_rc = -9, gl_rc = -9, idp_rc = -9;
    if (ctx.xart_slice[0] != '\0') {
        char xart_dev[48];
        snprintf(xart_dev, sizeof(xart_dev), "/dev/%s", ctx.xart_slice);
        xart_rc = mount_apfs_vol(&ctx, xart_dev, YGR_MNT_XART, false, false, YGR_TMPFS_MNT "/gigalocker.txt");
        if (xart_rc == 0) {
            ctx.xart_mounted = true;
            gl_rc = run_seputil_cmd(&ctx, "--gigalocker-init", 120, NULL);
            if (gl_rc == 0) {
                idp_rc = 0;
                ctx.gigalocker_ready = true;
            } else {
                char *idp_argv[] = { "/usr/libexec/init_data_protection", NULL };
                idp_rc = exec_tool(&ctx, idp_argv, 120, NULL);
                if (idp_rc == 0) ctx.gigalocker_ready = true;
            }
        }
    }
    snprintf(line, sizeof(line), "gigalocker: xr=%d gl=%d idp=%d", xart_rc, gl_rc, idp_rc);
    ctx_log(&ctx, line);
    ctx_append_report(&ctx, line);
    flush_logs_to_root(&ctx);
    if (!ctx.gigalocker_ready) {
        ctx_log(&ctx, "ERROR: gigalocker init failed; aborting safely");
        exit_code = 3;
        goto cleanup;
    }

    {
        int mrc = mount_apfs_vol(&ctx, data_dev, YGR_MNT_DATA, true, true, YGR_TMPFS_MNT "/mount_data.txt");
        snprintf(line, sizeof(line), "Data mount rc=%d", mrc);
        ctx_log(&ctx, line);
        ctx_append_report(&ctx, line);
        if (mrc != 0) {
            exit_code = 4;
            goto cleanup;
        }
        snapshot_activation_files(&ctx);
        uint8_t hint_one = 1, hint_four = 4;
        int rc1 = fsctl(YGR_MNT_DATA, YGR_FSCTL_CRYPTO_HINT, &hint_one, 0);
        int rc4 = fsctl(YGR_MNT_DATA, YGR_FSCTL_CRYPTO_HINT, &hint_four, 0);
        snprintf(line, sizeof(line), "crypto_hint(1)=%d crypto_hint(4)=%d", rc1, rc4);
        ctx_log(&ctx, line);
        ctx_append_report(&ctx, line);
        unmount_path(&ctx, YGR_MNT_DATA, false, YGR_TMPFS_MNT "/mount_data.txt");
    }
    flush_logs_to_root(&ctx);

    if (ctx.persist_dir[0] != '\0') {
        if (unmount_path(&ctx, YGR_MNT_ROOT, false, NULL) != 0) {
            unmount_path(&ctx, YGR_MNT_ROOT, true, NULL);
        }
    }

    if (ctx.xart_mounted) {
        run_seputil_cmd(&ctx, "--gigalocker-shutdown", 60, YGR_TMPFS_MNT "/gigalocker.txt");
        ctx.gigalocker_ready = false;
        int um_rc = -1;
        for (int attempt = 0; attempt < 10 && um_rc != 0; attempt++) {
            um_rc = unmount_path(&ctx, YGR_MNT_XART, false, NULL);
            if (um_rc != 0) {
                if (attempt == 4) run_seputil_cmd(&ctx, "--gigalocker-shutdown", 60, YGR_TMPFS_MNT "/gigalocker.txt");
                sleep(3);
            }
        }
        if (um_rc == 0) ctx.xart_mounted = false;
    }

    if (ctx.copied_files <= 0 || ctx.write_errors > 0) {
        ctx_log(&ctx, "ERROR: Activation backup empty or write-failed; refusing to split");
        ctx_append_report(&ctx, "ABORT: incomplete activation backup");
        exit_code = 5;
        goto cleanup;
    }

    {
        char *mig_argv[] = {
            "/System/Library/Filesystems/apfs.fs/apfs_migrator",
            "-o", "createtmpcp",
            "-v",
            "-l", YGR_TMPFS_MNT "/migrator.log",
            "-p", YGR_TMPFS_MNT "/migrator_verify.log",
            "-m", YGR_TMPFS_MNT "/migrator_metrics.log",
            "-t", "3600",
            raw_data_dev,
            NULL,
        };
        int mig_rc = exec_tool(&ctx, mig_argv, 3700, YGR_TMPFS_MNT "/migrator_stdout.txt");
        snprintf(line, sizeof(line), "apfs_migrator rc=%d (%s)", mig_rc, mig_rc == 0 ? "SUCCESS" : "FAILED");
        ctx_log(&ctx, line);
        ctx_append_report(&ctx, line);
        record_nvram_step(&ctx, mig_rc == 0 ? "mig=ok" : "mig=fail");

        if (mig_rc == 0) {
            char container_blk[48], container_raw[48];
            const char *sep = strrchr(ctx.data_slice, 's');
            int pref_len = sep ? (int)(sep - ctx.data_slice) : (int)strlen(ctx.data_slice);
            snprintf(container_blk, sizeof(container_blk), "/dev/%.*s", pref_len, ctx.data_slice);
            snprintf(container_raw, sizeof(container_raw), "/dev/r%.*s", pref_len, ctx.data_slice);
            int commit_rc = APFSContainerCommitTemporaryCheckpoint(container_blk);
            if (commit_rc != 0) commit_rc = APFSContainerCommitTemporaryCheckpoint(container_raw);
            snprintf(line, sizeof(line), "commit_checkpoint=%d", commit_rc);
            ctx_log(&ctx, line);
            ctx_append_report(&ctx, line);
            record_nvram_step(&ctx, commit_rc == 0 ? "commit=ok" : "commit=fail");
            exit_code = (commit_rc == 0) ? 0 : 7;
        } else {
            exit_code = 6;
        }
    }

    if (ctx.persist_dir[0] != '\0') {
        if (mount_apfs_vol(&ctx, root_dev, YGR_MNT_ROOT, false, false, NULL) != 0) {
            ctx.persist_dir[0] = '\0';
        }
    }

cleanup:
    if (ctx.gigalocker_ready) {
        run_seputil_cmd(&ctx, "--gigalocker-shutdown", 60, YGR_TMPFS_MNT "/gigalocker.txt");
    }
    if (ctx.xart_mounted) {
        unmount_path(&ctx, YGR_MNT_XART, false, NULL);
    }
    flush_logs_to_root(&ctx);
    if (ctx.persist_dir[0] != '\0') {
        unmount_path(&ctx, YGR_MNT_ROOT, false, NULL);
    }
    sync();

    ctx_log(&ctx, "========== yigitzra1n SPLIT SUMMARY ==========");
    char *cursor = ctx.report;
    while (*cursor != '\0') {
        char *nl = strchr(cursor, '\n');
        if (nl != NULL) *nl = '\0';
        ctx_log(&ctx, cursor);
        if (nl == NULL) break;
        cursor = nl + 1;
    }

    if (ctx.skip_reboot) {
        snprintf(line, sizeof(line), "=== Done (--no-reboot, exit_code=%d) ===", exit_code);
        ctx_log(&ctx, line);
        return exit_code;
    }
    ctx_log(&ctx, "=== Done. Rebooting in 20 seconds... ===");
    sleep(20);
    sync();
    reboot(0);
    return exit_code;
}
