#include <pwd.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <unistd.h>

int main(int argc, char **argv) {
    if (geteuid() == 0) {
        execv("/var/jb/usr/bin/login.real", argv);
        _exit(127);
    }
    setsid();
    ioctl(STDIN_FILENO, TIOCSCTTY, 0);
    tcsetpgrp(STDIN_FILENO, getpgrp());
    struct passwd *pw = getpwuid(getuid());
    const char *home = (pw && pw->pw_dir && pw->pw_dir[0]) ? pw->pw_dir : "/var/jb/var/mobile";
    const char *user = (pw && pw->pw_name && pw->pw_name[0]) ? pw->pw_name : "mobile";
    const char *shell = "/var/jb/usr/bin/bash";
    if (pw && pw->pw_shell && access(pw->pw_shell, X_OK) == 0) {
        shell = pw->pw_shell;
    } else if (access(shell, X_OK) != 0) {
        shell = "/var/jb/bin/sh";
    }
    setenv("HOME", home, 1);
    setenv("USER", user, 1);
    setenv("LOGNAME", user, 1);
    setenv("SHELL", shell, 1);
    setenv("LANG", "C", 1);
    setenv("LC_ALL", "C", 1);
    unsetenv("LC_CTYPE");
    setenv("PATH", "/var/jb/usr/local/sbin:/var/jb/usr/local/bin:/var/jb/usr/sbin:/var/jb/usr/bin:/var/jb/sbin:/var/jb/bin:/usr/sbin:/usr/bin:/sbin:/bin", 0);
    if (chdir(home) != 0) {
        chdir("/var/jb");
    }
    (void)argc;
    char *sargv[] = { "-bash", NULL };
    if (strstr(shell, "zsh")) sargv[0] = "-zsh";
    else if (strstr(shell, "dash") || strstr(shell, "/sh")) sargv[0] = "-sh";
    execv(shell, sargv);
    _exit(127);
}
