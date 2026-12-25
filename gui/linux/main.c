#define _GNU_SOURCE
#include <dirent.h>
#include <dlfcn.h>
#include <errno.h>
#include <limits.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>

static pid_t g_bridge_pid = -1;

static bool file_exists(const char *p) {
    struct stat st;
    return stat(p, &st) == 0;
}

static void mkdir_p(const char *path) {
    char tmp[PATH_MAX];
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

static void run_cp(const char *src, const char *dst) {
    if (!file_exists(src)) return;
    pid_t pid = fork();
    if (pid == 0) {
        execlp("cp", "cp", "-a", src, dst, (char *)NULL);
        _exit(127);
    }
    if (pid > 0) {
        int st = 0;
        waitpid(pid, &st, 0);
    }
}

static bool dir_has_content(const char *path) {
    DIR *d = opendir(path);
    if (!d) return false;
    struct dirent *ent;
    bool found = false;
    while ((ent = readdir(d)) != NULL) {
        if (strcmp(ent->d_name, ".") == 0 || strcmp(ent->d_name, "..") == 0 ||
            strcmp(ent->d_name, ".gitkeep") == 0 || strcmp(ent->d_name, ".tmp") == 0) {
            continue;
        }
        found = true;
        break;
    }
    closedir(d);
    return found;
}

static void migrate_data_dir_if_empty(const char *src_root, const char *dst_root, const char *name) {
    char s[PATH_MAX], d[PATH_MAX];
    snprintf(s, sizeof(s), "%s/%s", src_root, name);
    snprintf(d, sizeof(d), "%s/%s", dst_root, name);
    if (!dir_has_content(s) || dir_has_content(d)) return;
    if (file_exists(d)) {
        pid_t rm_p = fork();
        if (rm_p == 0) {
            execlp("rm", "rm", "-rf", d, (char *)NULL);
            _exit(127);
        }
        if (rm_p > 0) waitpid(rm_p, NULL, 0);
    }
    if (rename(s, d) != 0) {
        run_cp(s, dst_root);
    }
}

static void prepare_linux_workspace(char *out_root, size_t out_sz) {
    const char *env_root = getenv("YIGITZRA1N_GUI_ROOT");
    if (env_root && env_root[0]) {
        char check[PATH_MAX];
        snprintf(check, sizeof(check), "%s/yigitzra1n.sh", env_root);
        if (file_exists(check)) {
            snprintf(out_root, out_sz, "%s", env_root);
            return;
        }
    }

    const char *home = getenv("HOME");
    if (!home || !home[0]) home = "/tmp";

    char share_dir[PATH_MAX];
    snprintf(share_dir, sizeof(share_dir), "%s/.local/share/yigitzra1n", home);

    char exe_path[PATH_MAX];
    ssize_t n = readlink("/proc/self/exe", exe_path, sizeof(exe_path) - 1);
    if (n <= 0) {
        snprintf(out_root, out_sz, "%s", share_dir);
        return;
    }
    exe_path[n] = '\0';
    char *slash = strrchr(exe_path, '/');
    if (slash) *slash = '\0';

    char src_script[PATH_MAX];
    snprintf(src_script, sizeof(src_script), "%s/yigitzra1n.sh", exe_path);

    char real_exe[PATH_MAX] = {0};
    char real_share[PATH_MAX] = {0};
    if (!realpath(exe_path, real_exe)) snprintf(real_exe, sizeof(real_exe), "%s", exe_path);
    if (!realpath(share_dir, real_share)) snprintf(real_share, sizeof(real_share), "%s", share_dir);

    if (file_exists(src_script) && strcmp(real_exe, real_share) != 0) {
        mkdir_p(share_dir);
        const char *items[] = {
            "yigitzra1n.sh", "VERSION", "LICENSE", "README.md",
            "config", "entitlements", "scripts", "src", "targets", "tools", "gui", "yigitzra1n-gui", NULL
        };
        for (int i = 0; items[i]; i++) {
            char s[PATH_MAX], d[PATH_MAX];
            snprintf(s, sizeof(s), "%s/%s", exe_path, items[i]);
            snprintf(d, sizeof(d), "%s/%s", share_dir, items[i]);
            run_cp(s, share_dir);
            (void)d;
        }
        char ipsw_d[PATH_MAX];
        snprintf(ipsw_d, sizeof(ipsw_d), "%s/ipsw", share_dir);
        mkdir_p(ipsw_d);
        migrate_data_dir_if_empty(exe_path, share_dir, "ipsw");
        migrate_data_dir_if_empty(exe_path, share_dir, "build");
        migrate_data_dir_if_empty(exe_path, share_dir, "build/d111_ios18");
        migrate_data_dir_if_empty(exe_path, share_dir, "build/yigitzra1n.app");
        migrate_data_dir_if_empty(exe_path, share_dir, ".cache");
    }

    char installed_script[PATH_MAX];
    snprintf(installed_script, sizeof(installed_script), "%s/yigitzra1n.sh", share_dir);
    if (file_exists(installed_script)) {
        snprintf(out_root, out_sz, "%s", share_dir);
    } else {
        snprintf(out_root, out_sz, "%s", exe_path);
    }

    char icon_dir[PATH_MAX], icon_src[PATH_MAX], icon_dst[PATH_MAX];
    snprintf(icon_dir, sizeof(icon_dir), "%s/.local/share/icons/hicolor/256x256/apps", home);
    mkdir_p(icon_dir);
    snprintf(icon_src, sizeof(icon_src), "%s/gui/ui/icon.png", out_root);
    snprintf(icon_dst, sizeof(icon_dst), "%s/yigitzra1n.png", icon_dir);
    if (file_exists(icon_src)) run_cp(icon_src, icon_dst);

    char apps_dir[PATH_MAX], desktop_path[PATH_MAX];
    snprintf(apps_dir, sizeof(apps_dir), "%s/.local/share/applications", home);
    mkdir_p(apps_dir);
    snprintf(desktop_path, sizeof(desktop_path), "%s/yigitzra1n.desktop", apps_dir);
    FILE *df = fopen(desktop_path, "w");
    if (df) {
        fprintf(df,
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=yigitzra1n\n"
            "Comment=iOS 16.7.16 (iPhone 6s) & iOS 18.7.12 (iPhone 7 Plus)\n"
            "Exec=\"%s/yigitzra1n-gui\"\n"
            "Icon=yigitzra1n\n"
            "Terminal=false\n"
            "Categories=Utility;Development;\n",
            out_root);
        fclose(df);
        chmod(desktop_path, 0755);
    }

    char cli_script[PATH_MAX];
    snprintf(cli_script, sizeof(cli_script), "%s/yigitzra1n.sh", out_root);
    if (file_exists(cli_script)) {
        pid_t cp = fork();
        if (cp == 0) {
            setenv("YIGITZRA1N_QUIET_INSTALL", "1", 1);
            setenv("YIGITZRA1N_NO_UPDATE", "1", 1);
            freopen("/dev/null", "w", stdout);
            freopen("/dev/null", "w", stderr);
            execlp("bash", "bash", cli_script, "version", "--no-update", (char *)NULL);
            _exit(0);
        }
    }
}

static void cleanup_bridge(void) {
    if (g_bridge_pid > 0) {
        kill(g_bridge_pid, SIGTERM);
        usleep(120000);
        kill(g_bridge_pid, SIGKILL);
        waitpid(g_bridge_pid, NULL, WNOHANG);
        g_bridge_pid = -1;
    }
}

static void on_sig(int sig) {
    (void)sig;
    cleanup_bridge();
    _exit(0);
}

typedef void *(*fn_gtk_window_new)(int);
typedef void (*fn_gtk_init)(int *, char ***);
typedef void (*fn_gtk_main)(void);
typedef void (*fn_gtk_main_quit)(void);
typedef void (*fn_gtk_window_set_title)(void *, const char *);
typedef void (*fn_gtk_window_set_default_size)(void *, int, int);
typedef struct {
    int min_width;
    int min_height;
    int max_width;
    int max_height;
    int base_width;
    int base_height;
    int width_inc;
    int height_inc;
    double min_aspect;
    double max_aspect;
    int win_gravity;
} YgrGdkGeometry;
typedef void (*fn_gtk_window_set_geometry_hints)(void *, void *, YgrGdkGeometry *, int);
typedef int (*fn_gtk_window_set_icon_from_file)(void *, const char *, void **);
typedef void (*fn_gtk_container_add)(void *, void *);
typedef void (*fn_gtk_widget_show_all)(void *);
typedef unsigned long (*fn_g_signal_connect_data)(void *, const char *, void *, void *, void *, int);
typedef void *(*fn_webkit_web_view_new)(void);
typedef void (*fn_webkit_web_view_load_uri)(void *, const char *);

static fn_gtk_main_quit g_gtk_quit = NULL;

static void on_window_destroy(void *w, void *data) {
    (void)w; (void)data;
    if (g_gtk_quit) g_gtk_quit();
}

static bool try_launch_webkitgtk(int *argc, char ***argv, const char *url, const char *icon_path) {
    void *gtk = dlopen("libgtk-3.so.0", RTLD_LAZY | RTLD_GLOBAL);
    if (!gtk) return false;
    void *wk = dlopen("libwebkit2gtk-4.1.so.0", RTLD_LAZY);
    if (!wk) wk = dlopen("libwebkit2gtk-4.0.so.37", RTLD_LAZY);
    if (!wk) return false;

    fn_gtk_init p_init = (fn_gtk_init)dlsym(gtk, "gtk_init");
    fn_gtk_main p_main = (fn_gtk_main)dlsym(gtk, "gtk_main");
    g_gtk_quit = (fn_gtk_main_quit)dlsym(gtk, "gtk_main_quit");
    fn_gtk_window_new p_win = (fn_gtk_window_new)dlsym(gtk, "gtk_window_new");
    fn_gtk_window_set_title p_title = (fn_gtk_window_set_title)dlsym(gtk, "gtk_window_set_title");
    fn_gtk_window_set_default_size p_size = (fn_gtk_window_set_default_size)dlsym(gtk, "gtk_window_set_default_size");
    fn_gtk_window_set_geometry_hints p_geom = (fn_gtk_window_set_geometry_hints)dlsym(gtk, "gtk_window_set_geometry_hints");
    fn_gtk_window_set_icon_from_file p_icon = (fn_gtk_window_set_icon_from_file)dlsym(gtk, "gtk_window_set_icon_from_file");
    fn_gtk_container_add p_add = (fn_gtk_container_add)dlsym(gtk, "gtk_container_add");
    fn_gtk_widget_show_all p_show = (fn_gtk_widget_show_all)dlsym(gtk, "gtk_widget_show_all");
    fn_g_signal_connect_data p_sig = (fn_g_signal_connect_data)dlsym(gtk, "g_signal_connect_data");
    fn_webkit_web_view_new p_wv = (fn_webkit_web_view_new)dlsym(wk, "webkit_web_view_new");
    fn_webkit_web_view_load_uri p_load = (fn_webkit_web_view_load_uri)dlsym(wk, "webkit_web_view_load_uri");

    if (!p_init || !p_main || !g_gtk_quit || !p_win || !p_title || !p_size || !p_add || !p_show || !p_sig || !p_wv || !p_load) {
        return false;
    }

    p_init(argc, argv);
    void *win = p_win(0);
    p_title(win, "yigitzra1n");
    p_size(win, 1080, 720);
    if (p_geom) {
        YgrGdkGeometry geom;
        memset(&geom, 0, sizeof(geom));
        geom.min_width = 920;
        geom.min_height = 640;
        geom.max_width = 1240;
        geom.max_height = 860;
        p_geom(win, NULL, &geom, 2 | 4);
    }
    if (p_icon && icon_path && file_exists(icon_path)) {
        p_icon(win, icon_path, NULL);
    }
    void *wv = p_wv();
    p_add(win, wv);
    p_sig(win, "destroy", (void *)on_window_destroy, NULL, NULL, 0);
    p_load(wv, url);
    p_show(win);
    p_main();
    return true;
}

static bool has_cmd(const char *cmd) {
    char buf[256];
    snprintf(buf, sizeof(buf), "command -v %s >/dev/null 2>&1", cmd);
    return system(buf) == 0;
}

static void launch_browser_app_fallback(const char *url) {
    const char *browsers[] = {
        "google-chrome", "chromium", "chromium-browser", "brave-browser", "microsoft-edge", NULL
    };
    char app_arg[1024];
    snprintf(app_arg, sizeof(app_arg), "--app=%s", url);

    for (int i = 0; browsers[i]; i++) {
        if (has_cmd(browsers[i])) {
            pid_t bp = fork();
            if (bp == 0) {
                execlp(browsers[i], browsers[i], app_arg, "--window-size=1080,720", (char *)NULL);
                _exit(127);
            }
            if (bp > 0) {
                int st = 0;
                waitpid(bp, &st, 0);
                return;
            }
        }
    }

    fprintf(stderr, "[*] Opening yigitzra1n UI in default browser: %s\n", url);
    pid_t op = fork();
    if (op == 0) {
        execlp("xdg-open", "xdg-open", url, (char *)NULL);
        _exit(0);
    }
    int st = 0;
    waitpid(g_bridge_pid, &st, 0);
}

int main(int argc, char **argv) {
    signal(SIGINT, on_sig);
    signal(SIGTERM, on_sig);
    atexit(cleanup_bridge);

    char root_dir[PATH_MAX];
    prepare_linux_workspace(root_dir, sizeof(root_dir));

    char bridge_py[PATH_MAX];
    snprintf(bridge_py, sizeof(bridge_py), "%s/scripts/gui_bridge.py", root_dir);
    if (!file_exists(bridge_py)) {
        fprintf(stderr, "[ERROR] Missing %s\n", bridge_py);
        return 1;
    }

    int pfd[2];
    if (pipe(pfd) != 0) {
        perror("pipe");
        return 1;
    }

    pid_t pid = fork();
    if (pid < 0) {
        perror("fork");
        return 1;
    }
    if (pid == 0) {
        close(pfd[0]);
        dup2(pfd[1], STDOUT_FILENO);
        close(pfd[1]);
        if (chdir(root_dir) != 0) _exit(1);
        execlp("python3", "python3", bridge_py, "--root", root_dir, (char *)NULL);
        _exit(127);
    }
    close(pfd[1]);
    g_bridge_pid = pid;

    char line[512] = {0};
    size_t pos = 0;
    while (pos + 1 < sizeof(line)) {
        char ch = 0;
        ssize_t r = read(pfd[0], &ch, 1);
        if (r <= 0) break;
        if (ch == '\n') break;
        line[pos++] = ch;
    }
    close(pfd[0]);

    char port[32] = {0}, tok[128] = {0};
    if (sscanf(line, "READY %31s %127s", port, tok) != 2) {
        fprintf(stderr, "[ERROR] Failed to start yigitzra1n GUI bridge (%s)\n", line);
        return 1;
    }

    char url[512];
    snprintf(url, sizeof(url), "http://127.0.0.1:%s/?token=%s", port, tok);
    char icon_path[PATH_MAX];
    snprintf(icon_path, sizeof(icon_path), "%s/gui/ui/icon.png", root_dir);

    if (!getenv("YIGITZRA1N_GUI_HEADLESS")) {
        if (!try_launch_webkitgtk(&argc, &argv, url, icon_path)) {
            launch_browser_app_fallback(url);
        }
    } else {
        printf("%s\n", url);
        fflush(stdout);
    }

    cleanup_bridge();
    return 0;
}
