// Standalone benchmark observer. Build and run only on native macOS.
#ifndef __APPLE__
#error "macos-process-sampler requires native macOS and its SDK"
#endif
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <limits.h>
#include <libproc.h>
#include <mach/mach_time.h>
#include <poll.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <unistd.h>

#define TREE_CAP 64
#define PROCESS_CAP (2 * TREE_CAP)
#define SEEN_CAP 512

typedef struct { char path[PROC_PIDPATHINFO_MAXSIZE]; uint64_t dev, ino; } Image;
typedef struct { pid_t pid; uint64_t born; Image image; } Root;
typedef struct { pid_t pid, parent; } Edge;
typedef struct { Edge nodes[TREE_CAP]; size_t n; } Tree;
typedef struct { pid_t pid; uint64_t born, dev, ino; } Seen;
typedef struct { pid_t pid, parent; int owner; const char *role; Image image; struct rusage_info_v0 usage; } Row;

static FILE *report;
static Root roots[2];
static Image bun;
static Seen seen[SEEN_CAP];
static size_t seen_count;
static pid_t controller;

static void fail(const char *reason) {
    if (report) {
        fprintf(report, "{\"type\":\"error\",\"reason\":\"%s\"}\n", reason);
        fflush(report);
    }
    fprintf(stderr, "native sampler: %s (errno %d)\n", reason, errno);
    exit(2);
}

static uint64_t number(const char *text) {
    char *end;
    errno = 0;
    unsigned long long value = strtoull(text, &end, 10);
    if (errno || !*text || *text == '-' || *end || !value) fail("invalid positive integer");
    return (uint64_t)value;
}

static void string(FILE *file, const char *value) {
    fputc('"', file);
    for (const unsigned char *p = (const unsigned char *)value; *p; p++) {
        if (*p == '"' || *p == '\\') fprintf(file, "\\%c", *p);
        else if (*p < 0x20) fprintf(file, "\\u%04x", *p);
        else fputc(*p, file);
    }
    fputc('"', file);
}

static Image image_path(const char *path) {
    Image image = {0};
    struct stat stat;
    if (!realpath(path, image.path) || lstat(image.path, &stat) || !S_ISREG(stat.st_mode))
        fail("an executable path is not a canonical regular file");
    image.dev = (uint64_t)stat.st_dev;
    image.ino = (uint64_t)stat.st_ino;
    return image;
}

static Image image_pid(pid_t pid) {
    char path[PROC_PIDPATHINFO_MAXSIZE] = {0};
    int size = proc_pidpath(pid, path, sizeof(path));
    if (size <= 0 || size >= (int)sizeof(path)) fail("an owned executable path is unknown");
    return image_path(path);
}

static bool same_image(Image a, Image b) { return a.dev == b.dev && a.ino == b.ino; }

static struct rusage_info_v0 usage(pid_t pid) {
    struct rusage_info_v0 row = {0};
    if (proc_pid_rusage(pid, RUSAGE_INFO_V0, (rusage_info_t *)&row) ||
        !row.ri_proc_start_abstime || row.ri_proc_exit_abstime || !row.ri_phys_footprint)
        fail("an owned process is not live or its usage is unavailable");
    return row;
}

static void root_parent(pid_t pid) {
    struct proc_bsdinfo row = {0};
    if (proc_pidinfo(pid, PROC_PIDTBSDINFO, 0, &row, sizeof(row)) != (int)sizeof(row) ||
        row.pbi_pid != (uint32_t)pid || row.pbi_ppid != (uint32_t)controller || row.pbi_uid != getuid())
        fail("an application root is not the controller's own direct child");
}

static int pid_order(const void *a, const void *b) {
    pid_t left = ((const Edge *)a)->pid, right = ((const Edge *)b)->pid;
    return (left > right) - (left < right);
}

static Tree tree(pid_t root) {
    Tree result = {.nodes = {{root, controller}}, .n = 1};
    for (size_t at = 0; at < result.n; at++) {
        pid_t children[TREE_CAP] = {0};
        errno = 0;
        int bytes = proc_listpids(PROC_PPID_ONLY, (uint32_t)result.nodes[at].pid, children, sizeof(children));
        if (!bytes && errno) fail("child enumeration failed; zero is not a known empty list");
        if (bytes < 0 || bytes >= (int)sizeof(children) || bytes % (int)sizeof(pid_t)) fail("child list may be truncated");
        for (size_t i = 0; i < (size_t)bytes / sizeof(pid_t); i++) {
            if (children[i] <= 0) continue;
            for (size_t j = 0; j < result.n; j++)
                if (result.nodes[j].pid == children[i]) fail("duplicate or cycle in the owned tree");
            if (result.n == TREE_CAP) fail("owned tree exceeds its explicit bound");
            result.nodes[result.n++] = (Edge){children[i], result.nodes[at].pid};
        }
    }
    qsort(result.nodes, result.n, sizeof(Edge), pid_order);
    return result;
}

static bool same_tree(Tree a, Tree b) {
    if (a.n != b.n) return false;
    for (size_t i = 0; i < a.n; i++)
        if (a.nodes[i].pid != b.nodes[i].pid || a.nodes[i].parent != b.nodes[i].parent) return false;
    return true;
}

static void image_json(Image image) {
    fprintf(report, "\"image\":"); string(report, image.path);
    fprintf(report, ",\"device\":%" PRIu64 ",\"inode\":%" PRIu64, image.dev, image.ino);
}

static Row row(pid_t pid, pid_t parent, int owner) {
    Row value = {.pid = pid, .parent = parent, .owner = owner};
    value.usage = usage(pid);
    value.image = image_pid(pid);
    struct rusage_info_v0 after = usage(pid);
    if (value.usage.ri_proc_start_abstime != after.ri_proc_start_abstime ||
        !same_image(value.image, image_pid(pid))) fail("PID or image changed during one observation");
    uint64_t born = value.usage.ri_proc_start_abstime;
    if (pid == roots[owner].pid) {
        root_parent(pid);
        if (born != roots[owner].born || !same_image(value.image, roots[owner].image))
            fail("an application root differs from its declared birth or executable");
        value.role = owner ? "tk_python" : "rust";
    } else if (same_image(value.image, bun)) {
        if (owner != 0) fail("the Bun image is outside the Rust tree");
        value.role = "bun";
    } else value.role = owner ? "tk_python_child" : "rust_child";
    size_t i;
    for (i = 0; i < seen_count && seen[i].pid != pid; i++);
    if (i < seen_count) {
        if (seen[i].born != born || seen[i].dev != value.image.dev || seen[i].ino != value.image.ino)
            fail("an observed PID changed birth or executable");
    } else {
        if (seen_count == SEEN_CAP) fail("observed identities exceed their explicit bound");
        seen[seen_count++] = (Seen){pid, born, value.image.dev, value.image.ino};
    }
    return value;
}

static void sample(uint64_t seq, uint64_t deadline, uint64_t begin, uint64_t missed) {
    static Row rows[PROCESS_CAP];
    Tree before[2] = {tree(roots[0].pid), tree(roots[1].pid)};
    for (size_t i = 0; i < before[0].n; i++) for (size_t j = 0; j < before[1].n; j++)
        if (before[0].nodes[i].pid == before[1].nodes[j].pid) fail("application roots overlap");
    uint64_t read_begin = mach_absolute_time(), footprint = 0, resident = 0;
    size_t count = 0, buns = 0;
    for (int owner = 0; owner < 2; owner++) for (size_t i = 0; i < before[owner].n; i++) {
        pid_t pid = before[owner].nodes[i].pid;
        if (pid == getpid() || pid == controller) fail("observer or controller entered an application tree");
        rows[count] = row(pid, before[owner].nodes[i].parent, owner);
        struct rusage_info_v0 *u = &rows[count].usage;
        if (!strcmp(rows[count].role, "bun")) buns++;
        if (UINT64_MAX - footprint < u->ri_phys_footprint || UINT64_MAX - resident < u->ri_resident_size)
            fail("application usage total overflowed");
        footprint += u->ri_phys_footprint; resident += u->ri_resident_size; count++;
    }
    uint64_t read_end = mach_absolute_time();
    if (buns != 1) fail("the sample must contain exactly one real Bun image");
    if (!same_tree(before[0], tree(roots[0].pid)) || !same_tree(before[1], tree(roots[1].pid)))
        fail("application membership changed while reading a sample");
    struct rusage_info_v0 self = usage(getpid());
    uint64_t end = mach_absolute_time();
    fprintf(report, "{\"type\":\"sample\",\"seq\":%" PRIu64 ",\"deadline_mach\":%" PRIu64
            ",\"begin_mach\":%" PRIu64 ",\"read_begin_mach\":%" PRIu64 ",\"read_end_mach\":%" PRIu64
            ",\"end_mach\":%" PRIu64 ",\"missed_deadlines\":%" PRIu64 ",\"processes\":[",
            seq, deadline, begin, read_begin, read_end, end, missed);
    for (size_t i = 0; i < count; i++) {
        Row *p = &rows[i]; struct rusage_info_v0 *u = &p->usage;
        fprintf(report, "%s{\"role\":\"%s\",\"owner\":%d,\"pid\":%d,\"ppid\":%d,\"born\":%" PRIu64 ",",
                i ? "," : "", p->role, p->owner, p->pid, p->parent, u->ri_proc_start_abstime);
        image_json(p->image);
        fprintf(report, ",\"footprint\":%" PRIu64 ",\"resident\":%" PRIu64
                ",\"user_mach\":%" PRIu64 ",\"system_mach\":%" PRIu64 "}",
                u->ri_phys_footprint, u->ri_resident_size, u->ri_user_time, u->ri_system_time);
    }
    fprintf(report, "],\"physical_footprint_bytes\":%" PRIu64 ",\"resident_bytes\":%" PRIu64
            ",\"helper_footprint_bytes\":%" PRIu64 ",\"helper_resident_bytes\":%" PRIu64 "}\n",
            footprint, resident, self.ri_phys_footprint, self.ri_resident_size);
    if (fflush(report) || ferror(report)) fail("sample output could not be persisted");
}

int main(int argc, char **argv) {
    if (argc != 12) {
        fprintf(stderr, "usage: sampler OUT PERIOD_MS MAX_SAMPLES CONTROLLER RUST_PID RUST_BIRTH RUST_IMAGE UI_PID UI_BIRTH UI_IMAGE BUN_IMAGE\n");
        return 2;
    }
    uint64_t period_ms = number(argv[2]), limit = number(argv[3]), control = number(argv[4]);
    uint64_t rust_pid = number(argv[5]), ui_pid = number(argv[8]);
    if (period_ms < 10 || period_ms > 1000 || limit > 10000 || control > INT_MAX || rust_pid > INT_MAX || ui_pid > INT_MAX)
        fail("sampler arguments exceed their bounds");
    controller = (pid_t)control;
    if (getuid() == 0 || getppid() != controller || rust_pid == ui_pid || rust_pid == control || ui_pid == control)
        fail("sampler requires an ordinary controller and two distinct children");
    roots[0] = (Root){(pid_t)rust_pid, number(argv[6]), image_path(argv[7])};
    roots[1] = (Root){(pid_t)ui_pid, number(argv[9]), image_path(argv[10])};
    bun = image_path(argv[11]);
    (void)row(roots[0].pid, controller, 0); (void)row(roots[1].pid, controller, 1);
    mach_timebase_info_data_t timebase;
    if (mach_timebase_info(&timebase) || !timebase.numer || !timebase.denom) fail("Mach timebase unavailable");
    uint64_t period = (uint64_t)(((__uint128_t)period_ms * 1000000 * timebase.denom + timebase.numer - 1) / timebase.numer);
    if (!period) fail("native sample period rounded to zero");
    int fd = open(argv[1], O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600);
    if (fd < 0 || !(report = fdopen(fd, "w"))) fail("output must be a new private file");
    fprintf(report, "{\"type\":\"header\",\"version\":1,\"helper_pid\":%d,\"controller_pid\":%d,\"uid\":%u,"
            "\"period_ms\":%" PRIu64 ",\"period_mach\":%" PRIu64 ",\"max_samples\":%" PRIu64
            ",\"timebase_numer\":%u,\"timebase_denom\":%u,\"roots\":[",
            getpid(), controller, getuid(), period_ms, period, limit, timebase.numer, timebase.denom);
    for (int i = 0; i < 2; i++) {
        fprintf(report, "%s{\"role\":\"%s\",\"pid\":%d,\"born\":%" PRIu64 ",", i ? "," : "", i ? "tk_python" : "rust", roots[i].pid, roots[i].born);
        image_json(roots[i].image); fputc('}', report);
    }
    fprintf(report, "],\"bun\":{"); image_json(bun); fprintf(report, "}}\n"); fflush(report);
    puts("ready"); fflush(stdout);
    char command[80];
    bool start_requested = false;
    while (fgets(command, sizeof(command), stdin)) {
        unsigned long long nonce; char extra;
        if (sscanf(command, "clock %llu %c", &nonce, &extra) == 1) {
            printf("clock %llu %" PRIu64 " %u %u\n", nonce, mach_absolute_time(), timebase.numer, timebase.denom); fflush(stdout);
        } else if (!strcmp(command, "start\n")) { start_requested = true; break; }
        else fail("unknown startup command");
    }
    if (!start_requested) fail("controller startup command failed or disappeared");
    int flags = fcntl(STDIN_FILENO, F_GETFL);
    if (flags < 0 || fcntl(STDIN_FILENO, F_SETFL, flags | O_NONBLOCK)) fail("control pipe cannot be made nonblocking");
    uint64_t deadline = mach_absolute_time(), seq = 0, missed_total = 0;
    uint64_t started = deadline;
    char stop[6] = {0}; size_t stop_size = 0;
    for (;;) {
        while (mach_absolute_time() < deadline) {
            kern_return_t status = mach_wait_until(deadline);
            if (status != KERN_SUCCESS && status != KERN_ABORTED) fail("native deadline wait failed");
        }
        ssize_t received = read(STDIN_FILENO, stop + stop_size, sizeof(stop) - stop_size);
        if (received == 0 || (received < 0 && errno != EAGAIN && errno != EINTR)) fail("controller control pipe failed");
        if (received > 0) {
            stop_size += (size_t)received;
            if (stop_size == 5 && !memcmp(stop, "stop\n", 5)) break;
            if (stop_size >= 5 || memcmp(stop, "stop\n", stop_size)) fail("unknown sampling command");
        }
        if (getppid() != controller) fail("the sampler lost its owning controller");
        uint64_t begin = mach_absolute_time(), missed = (begin - deadline) / period;
        if (seq == limit) fail("maximum sample count reached without a stop command");
        sample(seq++, deadline, begin, missed); missed_total += missed;
        if (seq == 1) { printf("started %" PRIu64 "\n", started); fflush(stdout); }
        __uint128_t next = (__uint128_t)deadline + (__uint128_t)(missed + 1) * period;
        if (next > UINT64_MAX) fail("native deadline overflowed");
        deadline = (uint64_t)next;
    }
    if (!seq) fail("no samples were collected");
    struct rusage self;
    if (getrusage(RUSAGE_SELF, &self)) fail("sampler CPU usage is unavailable");
    fprintf(report, "{\"type\":\"complete\",\"samples\":%" PRIu64 ",\"missed_deadlines_total\":%" PRIu64
            ",\"stop_mach\":%" PRIu64 ",\"helper_user_cpu_before_footer_s\":%.9f,\"helper_system_cpu_before_footer_s\":%.9f}\n",
            seq, missed_total, mach_absolute_time(), self.ru_utime.tv_sec + self.ru_utime.tv_usec / 1e6,
            self.ru_stime.tv_sec + self.ru_stime.tv_usec / 1e6);
    if (fclose(report)) { report = NULL; fail("sample file close failed"); }
    report = NULL; printf("complete %" PRIu64 "\n", seq); fflush(stdout);
    return 0;
}
