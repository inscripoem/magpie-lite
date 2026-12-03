// Native observer validation fixture. These roots are not Magpie or its UI.
#ifndef __APPLE__
#error "native sampler fixture requires the macOS SDK"
#endif
#include <errno.h>
#include <libproc.h>
#include <mach/mach_time.h>
#include <poll.h>
#include <signal.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <sys/wait.h>
#include <unistd.h>
#include <fcntl.h>

typedef struct { pid_t pid; const char *kind; uint64_t born; int status; bool reaped; } Child;
static Child children[3];
static size_t count;
static bool cleaning, forced;
static volatile sig_atomic_t stopping;

static void signal_stop(int signal) { (void)signal; stopping = 1; }

static pid_t wait_child(Child *child, int options) {
    pid_t result;
    do { result = waitpid(child->pid, &child->status, options); } while (result < 0 && errno == EINTR);
    return result;
}

static void cleanup(void) {
    if (cleaning) return;
    cleaning = true;
    for (size_t i = 0; i < count; i++) {
        Child *child = &children[i];
        pid_t result = wait_child(child, WNOHANG);
        if (result == child->pid) child->reaped = true;
        else if (result < 0) { forced = true; child->reaped = true; }
        else if (kill(child->pid, SIGTERM) && errno != ESRCH) forced = true;
    }
    // Only our own unreaped fork children are ever signalled.
    for (size_t i = 0; i < count; i++) {
        Child *child = &children[i];
        for (int attempt = 0; !child->reaped && attempt < 200; attempt++) {
            pid_t result = wait_child(child, WNOHANG);
            if (result == child->pid) child->reaped = true;
            else if (result < 0 && errno != EINTR) { forced = true; child->reaped = true; }
            else usleep(10000);
        }
        if (!child->reaped) {
            forced = true;
            kill(child->pid, SIGKILL);
            while (waitpid(child->pid, &child->status, 0) < 0 && errno == EINTR) {}
            child->reaped = true;
        }
    }
}

static void fail(const char *reason) {
    fprintf(stderr, "sampler fixture: %s (errno %d)\n", reason, errno);
    cleanup(); exit(2);
}

static uint64_t birth(pid_t pid) {
    struct rusage_info_v0 usage = {0};
    if (proc_pid_rusage(pid, RUSAGE_INFO_V0, (rusage_info_t *)&usage) ||
        !usage.ri_proc_start_abstime || usage.ri_proc_exit_abstime)
        fail("child birth is unavailable");
    return usage.ri_proc_start_abstime;
}

static void ready(int fd) {
    const char message[] = "ready\n";
    size_t sent = 0;
    while (sent < sizeof(message) - 1) {
        ssize_t result = write(fd, message + sent, sizeof(message) - 1 - sent);
        if (result < 0 && errno == EINTR) continue;
        if (result <= 0) _exit(125);
        sent += (size_t)result;
    }
    close(fd);
}

static void spawn(const char *self, const char *bun, const char *script, bool is_bun) {
    int pipefd[2];
    if (pipe(pipefd)) fail("ready pipe creation failed");
    pid_t pid = fork();
    if (pid < 0) fail("fixture fork failed");
    if (!pid) {
        close(pipefd[0]);
        char descriptor[24]; snprintf(descriptor, sizeof(descriptor), "%d", pipefd[1]);
        int null = open("/dev/null", O_RDWR);
        if (null < 0 || dup2(null, STDIN_FILENO) < 0 || dup2(null, STDOUT_FILENO) < 0) _exit(126);
        if (null > STDERR_FILENO) close(null);
        if (is_bun) {
            if (setenv("MAGPIE_LITE_SAMPLER_READY_FD", descriptor, 1)) _exit(126);
            execl(bun, bun, "run", script, (char *)NULL);
        } else execl(self, self, "worker", descriptor, (char *)NULL);
        _exit(127);
    }
    close(pipefd[1]);
    Child *child = &children[count++];
    *child = (Child){.pid = pid, .kind = is_bun ? "bun" : "worker"};
    char message[7] = {0}; size_t received = 0;
    for (int attempt = 0; received < 6 && attempt < 50 && !stopping; attempt++) {
        struct pollfd wait = {.fd = pipefd[0], .events = POLLIN};
        int available = poll(&wait, 1, 100);
        if (available < 0 && errno == EINTR) continue;
        if (available < 0) fail("ready poll failed");
        if (!available) continue;
        ssize_t bytes = read(pipefd[0], message + received, 6 - received);
        if (bytes < 0 && errno == EINTR) continue;
        if (bytes <= 0) break;
        received += (size_t)bytes;
    }
    close(pipefd[0]);
    if (received != 6 || memcmp(message, "ready\n", 6)) fail("child did not report ready");
    child->born = birth(pid);
}

int main(int argc, char **argv) {
    if (argc == 3 && !strcmp(argv[1], "worker")) {
        char *end; long fd = strtol(argv[2], &end, 10);
        if (*end || fd < 3 || fd > 1024) return 2;
        ready((int)fd);
        for (;;) pause();
    }
    if (argc != 6 || strcmp(argv[1], "root") || getuid() == 0) return 2;
    if (strlen(argv[4]) != 1 || argv[4][0] < '0' || argv[4][0] > '2' || strcmp(argv[5], "1")) return 2;
    int buns = argv[4][0] - '0';
    struct sigaction action = {.sa_handler = signal_stop};
    sigemptyset(&action.sa_mask);
    if (sigaction(SIGTERM, &action, NULL) || sigaction(SIGINT, &action, NULL)) fail("signal setup failed");
    for (int i = 0; i < buns; i++) spawn(argv[0], argv[2], argv[3], true);
    spawn(argv[0], argv[2], argv[3], false);
    printf("{\"type\":\"ready\",\"pid\":%d,\"ppid\":%d,\"born\":%llu,\"children\":[", getpid(), getppid(), (unsigned long long)birth(getpid()));
    for (size_t i = 0; i < count; i++)
        printf("%s{\"pid\":%d,\"kind\":\"%s\",\"born\":%llu}", i ? "," : "", children[i].pid, children[i].kind, (unsigned long long)children[i].born);
    puts("]}"); fflush(stdout);
    char command[16];
    bool invalid = false;
    while (!stopping && fgets(command, sizeof(command), stdin)) {
        if (!strcmp(command, "stop\n")) break;
        invalid = true; break;
    }
    cleanup();
    printf("{\"type\":\"stopped\",\"forced\":%s,\"reaped\":[", forced ? "true" : "false");
    for (size_t i = 0; i < count; i++) printf("%s%d", i ? "," : "", children[i].pid);
    puts("]}"); fflush(stdout);
    return invalid || forced ? 2 : 0;
}
