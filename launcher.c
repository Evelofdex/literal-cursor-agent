#define _POSIX_C_SOURCE 200809L

#include <errno.h>
#include <fcntl.h>
#include <libgen.h>
#include <limits.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

static volatile pid_t g_ydotoold_pid = -1;
static volatile pid_t g_app_pid = -1;

static void cleanup_children(void) {
    if (g_ydotoold_pid > 0) {
        kill(g_ydotoold_pid, SIGTERM);
        waitpid(g_ydotoold_pid, NULL, 0);
        g_ydotoold_pid = -1;
    }
}

static void handle_sig(int sig) {
    if (g_app_pid > 0) {
        kill(g_app_pid, sig);
    }
}

static void ensure_dir(const char *path) {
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

static int is_socket_ready(const char *runtime_dir) {
    struct stat st;
    if (stat("/tmp/.ydotool_socket", &st) == 0 && S_ISSOCK(st.st_mode)) {
        return 1;
    }
    if (runtime_dir && runtime_dir[0]) {
        char buf[PATH_MAX];
        snprintf(buf, sizeof(buf), "%s/.ydotool_socket", runtime_dir);
        if (stat(buf, &st) == 0 && S_ISSOCK(st.st_mode)) {
            return 1;
        }
    }
    return 0;
}

static int ydotoold_running(void) {
    return system("pgrep -x ydotoold >/dev/null 2>&1") == 0;
}

int main(int argc, char **argv) {
    char exe_path[PATH_MAX];
    ssize_t len = readlink("/proc/self/exe", exe_path, sizeof(exe_path) - 1);
    if (len <= 0) {
        perror("readlink");
        return 1;
    }
    exe_path[len] = '\0';

    char exe_copy[PATH_MAX];
    snprintf(exe_copy, sizeof(exe_copy), "%s", exe_path);
    const char *root_dir = dirname(exe_copy);

    char python_bin[PATH_MAX];
    char run_py[PATH_MAX];
    snprintf(python_bin, sizeof(python_bin), "%s/.venv/bin/python", root_dir);
    snprintf(run_py, sizeof(run_py), "%s/run.py", root_dir);

    if (access(python_bin, X_OK) != 0) {
        fprintf(stderr, "Virtual environment not found. Run ./install.sh first.\n");
        return 1;
    }

    int foreground = 0;
    for (int i = 1; i < argc; i++) {
        if (strcmp(argv[i], "--headless") == 0 ||
            strcmp(argv[i], "--console") == 0 ||
            strcmp(argv[i], "--foreground") == 0) {
            foreground = 1;
        }
    }

    char cache_dir[PATH_MAX];
    char log_path[PATH_MAX + 16];
    const char *xdg_cache = getenv("XDG_CACHE_HOME");
    const char *home = getenv("HOME");
    if (xdg_cache && xdg_cache[0]) {
        snprintf(cache_dir, sizeof(cache_dir), "%s/cursor-ai-agent", xdg_cache);
    } else if (home && home[0]) {
        snprintf(cache_dir, sizeof(cache_dir), "%s/.cache/cursor-ai-agent", home);
    } else {
        snprintf(cache_dir, sizeof(cache_dir), "/tmp/cursor-ai-agent-%d", (int)getuid());
    }
    ensure_dir(cache_dir);
    snprintf(log_path, sizeof(log_path), "%s/app.log", cache_dir);

    if (!foreground) {
        pid_t pid = fork();
        if (pid < 0) {
            perror("fork");
            return 1;
        }
        if (pid > 0) {
            printf("Kursor AI Agent started in background (PID %d). Log: %s\n", (int)pid, log_path);
            return 0;
        }
        if (setsid() < 0) {
            _exit(1);
        }
        int devnull = open("/dev/null", O_RDONLY);
        int logfd = open(log_path, O_WRONLY | O_CREAT | O_TRUNC, 0644);
        if (devnull >= 0) {
            dup2(devnull, STDIN_FILENO);
            close(devnull);
        }
        if (logfd >= 0) {
            dup2(logfd, STDOUT_FILENO);
            dup2(logfd, STDERR_FILENO);
            close(logfd);
        }
    }

    if (chdir(root_dir) != 0) {
        perror("chdir");
        return 1;
    }

    signal(SIGINT, handle_sig);
    signal(SIGTERM, handle_sig);

    const char *runtime_dir = getenv("XDG_RUNTIME_DIR");
    if (!ydotoold_running()) {
        pid_t ypid = fork();
        if (ypid == 0) {
            int dn = open("/dev/null", O_RDWR);
            if (dn >= 0) {
                dup2(dn, STDIN_FILENO);
                dup2(dn, STDOUT_FILENO);
                dup2(dn, STDERR_FILENO);
                close(dn);
            }
            execlp("ydotoold", "ydotoold", (char *)NULL);
            _exit(127);
        }
        if (ypid > 0) {
            g_ydotoold_pid = ypid;
            struct timespec ts = {0, 50000000L};
            for (int i = 0; i < 20; i++) {
                if (is_socket_ready(runtime_dir)) {
                    break;
                }
                nanosleep(&ts, NULL);
            }
        }
    }

    char **py_argv = calloc((size_t)argc + 2, sizeof(char *));
    if (!py_argv) {
        cleanup_children();
        return 1;
    }
    int out_i = 0;
    py_argv[out_i++] = python_bin;
    py_argv[out_i++] = run_py;
    for (int i = 1; i < argc; i++) {
        if (strcmp(argv[i], "--foreground") == 0 || strcmp(argv[i], "--console") == 0) {
            continue;
        }
        py_argv[out_i++] = argv[i];
    }
    py_argv[out_i] = NULL;

    pid_t apid = fork();
    if (apid == 0) {
        execv(python_bin, py_argv);
        perror("execv");
        _exit(127);
    }
    free(py_argv);

    if (apid < 0) {
        cleanup_children();
        return 1;
    }

    g_app_pid = apid;
    int status = 0;
    while (waitpid(apid, &status, 0) < 0 && errno == EINTR) {
    }
    g_app_pid = -1;
    cleanup_children();

    if (WIFEXITED(status)) {
        return WEXITSTATUS(status);
    }
    return 0;
}
