#include <copyfile.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

static int wait_child(pid_t pid) {
    int st = 0;
    pid_t r;
    do {
        r = waitpid(pid, &st, 0);
    } while (r < 0 && errno == EINTR);
    if (r < 0 || !WIFEXITED(st)) return -1;
    return WEXITSTATUS(st);
}

static int run_sh(const char *cmd) {
    pid_t pid = fork();
    if (pid == 0) {
        const char *sh = access("/cores/binpack/bin/sh", X_OK) == 0 ? "/cores/binpack/bin/sh" : "/bin/sh";
        char *argv[] = { (char *)sh, "-c", (char *)cmd, NULL };
        execv(sh, argv);
        _exit(127);
    }
    if (pid > 0) return wait_child(pid);
    return -1;
}

static int wait_mobile_data(void) {
    struct stat st;
    for (int i = 0; i < 60; i++) {
        if (stat("/private/var/mobile/Library/Preferences", &st) == 0 && S_ISDIR(st.st_mode)) {
            return 0;
        }
        sleep(1);
    }
    fprintf(stderr, "ygr_a10_daemon: /private/var/mobile/Library/Preferences unavailable after 60s\n");
    return -1;
}

int main(void) {

    if (wait_mobile_data() != 0) {
        return 1;
    }

    int rc = run_sh(
        "PATH=/cores/binpack/usr/sbin:/cores/binpack/usr/bin:/cores/binpack/sbin:/cores/binpack/bin:/usr/sbin:/usr/bin:/sbin:/bin; "
        "/sbin/mount -uw / 2>/dev/null || true; "

        "if [ -f /System/Library/LaunchDaemons/com.apple.jetsamproperties.J171.plist ] && [ ! -f /System/Library/LaunchDaemons/com.apple.jetsamproperties.D111.plist ]; then "
        "  for jt in D111 D101; do "
        "    cp -f /System/Library/LaunchDaemons/com.apple.jetsamproperties.J171.plist \"/System/Library/LaunchDaemons/com.apple.jetsamproperties.${jt}.plist\" 2>/dev/null || true; "
        "    chown 0:0 \"/System/Library/LaunchDaemons/com.apple.jetsamproperties.${jt}.plist\" 2>/dev/null || true; "
        "    chmod 644 \"/System/Library/LaunchDaemons/com.apple.jetsamproperties.${jt}.plist\" 2>/dev/null || true; "
        "  done; "
        "fi; "

        "FB_MARK=/private/var/mobile/Library/Preferences/.ygr_a10_firstboot_done; "
        "if [ ! -f \"$FB_MARK\" ]; then "
        "  if [ -d /staged_system_apps ]; then "
        "    if [ ! -d /private/var/staged_system_apps/Camera.app ]; then "
        "      rm -rf /private/var/staged_system_apps 2>/dev/null || true; "
        "      mv /staged_system_apps /private/var/staged_system_apps 2>/dev/null || (cp -a /staged_system_apps /private/var/staged_system_apps 2>/dev/null && rm -rf /staged_system_apps); "
        "    else "
        "      rm -rf /staged_system_apps 2>/dev/null || true; "
        "    fi; "
        "    rm -f /private/var/mobile/Library/Preferences/com.apple.cameracapture.volatile.plist; "
        "    if [ ! -f /var/containers/Shared/SystemGroup/systemgroup.com.apple.mobilegestaltcache/Library/Caches/com.apple.MobileGestalt.plist.yigitzra1n.orig ]; then "
        "      rm -f /var/containers/Shared/SystemGroup/systemgroup.com.apple.mobilegestaltcache/Library/Caches/com.apple.MobileGestalt.plist; "
        "    fi; "
        "  fi; "
        "  if [ -d /private/var/staged_system_apps/Camera.app ]; then "
        "    : > \"$FB_MARK\"; "
        "  else "
        "    echo 'ygr_a10_daemon: first-boot staging incomplete' >&2; "
        "  fi; "
        "fi; "

        "JB_OFF=/var/mobile/Library/Preferences/com.yigitzra1n.jb_removed; "
        "if [ ! -f \"$JB_OFF\" ]; then "
        "  if [ -d /usr/local/procursus ] && [ ! -f /private/var/jb/.yigitzra1n_ready ]; then "
        "    mkdir -p /private/var/jb; "
        "    cp -RPp /usr/local/procursus/. /private/var/jb/ 2>/dev/null || true; "
        "    : > /private/var/jb/.procursus_strapped; "
        "    : > /private/var/jb/.yigitzra1n_ready; "
        "  fi; "
        "  if [ -d /private/var/jb ]; then "
        "    mkdir -p /private/var/jb/var/mobile/Library/Caches /private/var/jb/var/mobile/Library/Preferences /private/var/jb/var/lib/apt/sileolists/partial /private/var/jb/var/cache/apt/archives/partial /private/var/jb/var/tmp 2>/dev/null || true; "
        "    if [ -x /var/jb/usr/sbin/pwd_mkdb ] && [ -r /var/jb/etc/master.passwd ] && { [ ! -s /var/jb/etc/pwd.db ] || [ ! -s /var/jb/etc/spwd.db ]; }; then "
        "      chmod 600 /var/jb/etc/master.passwd 2>/dev/null || true; "
        "      chown 0:0 /var/jb/etc/master.passwd 2>/dev/null || true; "
        "      /var/jb/usr/sbin/pwd_mkdb -p -d /var/jb/etc /var/jb/etc/master.passwd 2>/dev/null || true; "
        "    fi; "
        "    chown -R 501:501 /private/var/jb/var/mobile /private/var/jb/var/lib/apt/sileolists 2>/dev/null || true; "
        "    chmod 775 /private/var/jb/var/lib/apt/sileolists /private/var/jb/var/lib/apt/sileolists/partial 2>/dev/null || true; "
        "    chmod 1777 /private/var/jb/var/cache/apt/archives /private/var/jb/var/cache/apt/archives/partial /private/var/jb/var/tmp 2>/dev/null || true; "
        "  fi; "
        "  if [ -f /Applications/Sileo.app/giveMeRoot ]; then "
        "    chown 0:0 /Applications/Sileo.app/giveMeRoot 2>/dev/null || true; "
        "    chmod 4755 /Applications/Sileo.app/giveMeRoot 2>/dev/null || true; "
        "  fi; "
        "  if [ -x /var/jb/usr/libexec/firmware ] && [ ! -f /private/var/jb/.yigitzra1n_fw_ready ]; then "
        "    /var/jb/usr/libexec/firmware >/dev/null 2>&1 && : > /private/var/jb/.yigitzra1n_fw_ready || true; "
        "  fi; "
        "fi; "

        "if [ -d /Applications/yigitzra1n.app ] || [ -d /Applications/Sileo.app ]; then "
        "  chown -R 0:0 /Applications/yigitzra1n.app /Applications/Sileo.app 2>/dev/null || true; "
        "  chmod -R a+rX /Applications/yigitzra1n.app /Applications/Sileo.app 2>/dev/null || true; "
        "  chmod 755 /Applications/yigitzra1n.app/yigitzra1n /Applications/yigitzra1n.app/yigitzra1n-helper /Applications/Sileo.app/Sileo 2>/dev/null || true; "
        "  if [ -f /Applications/Sileo.app/giveMeRoot ]; then chmod 4755 /Applications/Sileo.app/giveMeRoot 2>/dev/null || true; fi; "
        "fi; "

        "( i=0; while [ $i -lt 45 ]; do "
        "    for c in /private/var/containers/Bundle/Application/*/Camera.app/Camera; do "
        "      [ -f \"$c\" ] || continue; "
        "      if [ -f /usr/share/yigitzra1n/Camera ] && ! grep -qa libygr_camera.dylib \"$c\" 2>/dev/null; then "
        "        tmp=\"${c}.ygr-new\"; "
        "        if cp -p /usr/share/yigitzra1n/Camera \"$tmp\" && chmod 755 \"$tmp\" && mv -f \"$tmp\" \"$c\"; then "
        "          true; "
        "        else "
        "          rm -f \"$tmp\"; "
        "        fi; "
        "      fi; exit 0; "
        "    done; sleep 2; i=$((i+1)); done ) >/dev/null 2>&1 & "
    );
    if (rc != 0) {
        fprintf(stderr, "ygr_a10_daemon: boot script returned %d\n", rc);
    }

    {
        int sim_present = 0;
        FILE *sf = fopen("/var/mobile/Library/Preferences/com.yigitzra1n.sim_state", "r");
        if (sf) {
            int ch = fgetc(sf);
            if (ch == '1') sim_present = 1;
            fclose(sf);
        }
        struct stat st_mob, st_sb;
        if (!sim_present &&
            stat("/private/var/mobile", &st_mob) == 0 && S_ISDIR(st_mob.st_mode) &&
            access("/usr/local/share/yigitzra1n/.statusbar_disabled", F_OK) != 0 &&
            access("/usr/local/share/yigitzra1n/statusBarOverrides", R_OK) == 0 &&
            (stat("/private/var/mobile/Library/SpringBoard/statusBarOverrides", &st_sb) != 0 ||
             st_sb.st_size != 3944)) {
            struct stat st_lib;
            if (stat("/private/var/mobile/Library", &st_lib) != 0) {
                mkdir("/private/var/mobile/Library", 0755);
                chown("/private/var/mobile/Library", 501, 501);
            }
            if (stat("/private/var/mobile/Library/SpringBoard", &st_lib) != 0) {
                mkdir("/private/var/mobile/Library/SpringBoard", 0755);
                chown("/private/var/mobile/Library/SpringBoard", 501, 501);
            }
            copyfile("/usr/local/share/yigitzra1n/statusBarOverrides",
                     "/private/var/mobile/Library/SpringBoard/statusBarOverrides",
                     NULL, COPYFILE_DATA);
            chmod("/private/var/mobile/Library/SpringBoard/statusBarOverrides", 0644);
            chown("/private/var/mobile/Library/SpringBoard/statusBarOverrides", 501, 501);
        }
    }

    return 0;
}
