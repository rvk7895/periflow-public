/*
 * periflow.app launcher.
 *
 * macOS grants Accessibility to the *responsible* process and every child it
 * spawns. Without this launcher the responsible process is the python
 * interpreter itself, so the grant would cover every script that python ever
 * runs. This tiny signed binary is what launchd starts instead: it spawns
 * python as a child (not exec, which would swap the identity back to python),
 * forwards SIGTERM/SIGINT/SIGHUP, and exits with the child's status. The
 * Accessibility entry then reads "periflow" and covers only this daemon.
 *
 * PERIFLOW_PYTHON and PERIFLOW_SCRIPT are baked in at build time by
 * install-launchagent.sh.
 */
#include <errno.h>
#include <signal.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>

extern char **environ;

#ifndef PERIFLOW_PYTHON
#error "build with -DPERIFLOW_PYTHON=\"/path/to/python\""
#endif
#ifndef PERIFLOW_SCRIPT
#error "build with -DPERIFLOW_SCRIPT=\"/path/to/periflowd\""
#endif

static volatile pid_t child = 0;

static void forward(int sig) {
    if (child > 0) kill(child, sig);
}

int main(int argc, char **argv) {
    /* python <script> <our args...> NULL */
    char **args = calloc((size_t)argc + 2, sizeof(char *));
    if (args == NULL) return 70;
    args[0] = PERIFLOW_PYTHON;
    args[1] = PERIFLOW_SCRIPT;
    for (int i = 1; i < argc; i++) args[i + 1] = argv[i];

    struct sigaction sa;
    memset(&sa, 0, sizeof sa);
    sa.sa_handler = forward;
    sigaction(SIGTERM, &sa, NULL);
    sigaction(SIGINT, &sa, NULL);
    sigaction(SIGHUP, &sa, NULL);

    pid_t pid;
    int rc = posix_spawn(&pid, PERIFLOW_PYTHON, NULL, NULL, args, environ);
    if (rc != 0) {
        fprintf(stderr, "periflow launcher: cannot start %s: %s\n", PERIFLOW_PYTHON, strerror(rc));
        return 71;
    }
    child = pid;

    int status;
    while (waitpid(pid, &status, 0) < 0) {
        if (errno != EINTR) return 72;
    }
    if (WIFEXITED(status)) return WEXITSTATUS(status);
    if (WIFSIGNALED(status)) return 128 + WTERMSIG(status);
    return 1;
}
