// Diagnostic fixture for macOS, not a production dependency.
#import <AppKit/AppKit.h>
#import <WebKit/WebKit.h>
#include <errno.h>
#include <libproc.h>
#include <signal.h>
#include <stdint.h>
#include <stdlib.h>
#include <sys/proc_info.h>
#include <sys/resource.h>
#include <unistd.h>

// XNU's private PROC_PIDCOALITIONINFO flavor starts with two 64-bit
// coalition IDs, resource then jetsam. Supply spare space for reserved
// fields and validate the returned byte count at runtime.
static int coalitionIDs(pid_t pid, uint64_t ids[2]) {
    uint64_t info[32] = {0};
    errno = 0;
    int n = proc_pidinfo(pid, 20, 0, info, (int)sizeof(info));
    if (n < (int)(2 * sizeof(info[0]))) return errno ? errno : ENOTSUP;
    ids[0] = info[0];
    ids[1] = info[1];
    return 0;
}

static NSArray<NSNumber *> *sameUserPIDs(void) {
    int size = proc_listpids(PROC_UID_ONLY, geteuid(), NULL, 0);
    if (size <= 0 || size > 1024 * 1024) return nil;
    NSMutableData *buffer = [NSMutableData dataWithLength:(NSUInteger)size + 4096];
    int n = proc_listpids(PROC_UID_ONLY, geteuid(), buffer.mutableBytes, (int)buffer.length);
    if (n <= 0 || n >= (int)buffer.length || n % (int)sizeof(pid_t) != 0) return nil;
    NSMutableArray<NSNumber *> *pids = [NSMutableArray array];
    const pid_t *values = buffer.bytes;
    for (int i = 0; i < n / (int)sizeof(*values); i++) {
        if (values[i] > 0) [pids addObject:@(values[i])];
    }
    return pids;
}

static NSDictionary *usage(pid_t pid) {
    struct proc_bsdinfo before = {0}, after = {0};
    struct rusage_info_v0 r = {0};
    errno = 0;
    if (proc_pidinfo(pid, PROC_PIDTBSDINFO, 0, &before, sizeof(before)) != sizeof(before)) {
        return @{@"pid": @(pid), @"bsd_info_errno": @(errno ? errno : ENOTSUP)};
    }
    if (before.pbi_uid != geteuid()) return @{@"pid": @(pid), @"different_uid": @YES};
    if (proc_pid_rusage(pid, RUSAGE_INFO_V0, (rusage_info_t *)&r) != 0) {
        return @{@"pid": @(pid), @"rusage_errno": @(errno ? errno : ENOTSUP)};
    }
    if (proc_pidinfo(pid, PROC_PIDTBSDINFO, 0, &after, sizeof(after)) != sizeof(after)
        || before.pbi_start_tvsec != after.pbi_start_tvsec
        || before.pbi_start_tvusec != after.pbi_start_tvusec
        || after.pbi_uid != before.pbi_uid || r.ri_proc_exit_abstime != 0) {
        return @{@"pid": @(pid), @"identity_changed": @YES};
    }
    return @{@"pid": @(pid), @"ppid": @(after.pbi_ppid),
             @"start_abstime": @(r.ri_proc_start_abstime),
             @"physical_footprint_bytes": @(r.ri_phys_footprint),
             @"resident_bytes": @(r.ri_resident_size)};
}

static NSArray<NSNumber *> *members(unsigned index, uint64_t group, NSUInteger *unreadable) {
    NSArray<NSNumber *> *pids = sameUserPIDs();
    if (!pids) return nil;
    NSMutableSet<NSNumber *> *result = [NSMutableSet set];
    for (NSNumber *number in pids) {
        uint64_t ids[2];
        int err = coalitionIDs(number.intValue, ids);
        if (err) {
            if (err != ESRCH) (*unreadable)++;
        } else if (ids[index] == group) {
            [result addObject:number];
        }
    }
    return [result.allObjects sortedArrayUsingSelector:@selector(compare:)];
}

static NSDictionary *groupReport(unsigned index, uint64_t group, uint64_t control,
                                 NSSet<NSNumber *> *expected) {
    if (group <= 1 || control == 0 || group == control) {
        return @{@"id": @(group), @"control_id": @(control),
                 @"supported": @NO, @"reason": @"no isolated coalition"};
    }
    NSUInteger unreadable = 0;
    NSArray<NSNumber *> *first = members(index, group, &unreadable);
    if (!first) return @{@"id": @(group), @"supported": @NO, @"reason": @"PID list unavailable"};
    NSSet<NSNumber *> *firstSet = [NSSet setWithArray:first];
    NSMutableSet<NSNumber *> *missing = [expected mutableCopy];
    [missing minusSet:firstSet];
    NSMutableSet<NSNumber *> *unattributed = [firstSet mutableCopy];
    [unattributed minusSet:expected];
    NSMutableArray *rows = [NSMutableArray array];
    uint64_t bytes = 0;
    BOOL everyRead = YES;
    for (NSNumber *number in first) {
        // Coalition identity is not permission to inspect unknown processes.
        if (![expected containsObject:number]) continue;
        NSDictionary *row = usage(number.intValue);
        [rows addObject:row];
        NSNumber *footprint = row[@"physical_footprint_bytes"];
        if (!footprint || footprint.unsignedLongLongValue == 0) everyRead = NO;
        bytes += footprint.unsignedLongLongValue;
    }
    NSArray<NSNumber *> *last = members(index, group, &unreadable);
    BOOL stable = [first isEqualToArray:last];
    BOOL supported = missing.count == 0 && unattributed.count == 0 && everyRead && stable && unreadable == 0;
    NSMutableDictionary *result = [@{@"id": @(group), @"control_id": @(control),
         @"supported": @(supported), @"stable_membership": @(stable),
         @"unreadable_membership_queries": @(unreadable),
         @"unattributed_member_count": @(unattributed.count),
         @"missing_known_pids": [missing.allObjects sortedArrayUsingSelector:@selector(compare:)],
         @"members": rows} mutableCopy];
    if (supported) result[@"same_uid_footprint_sum_bytes"] = @(bytes);
    return result;
}

static pid_t selectorPID(id object, NSString *selectorName, NSMutableSet<NSString *> *unavailable) {
    SEL selector = NSSelectorFromString(selectorName);
    if (![object respondsToSelector:selector]) {
        [unavailable addObject:selectorName];
        return 0;
    }
    pid_t (*invoke)(id, SEL) = (pid_t (*)(id, SEL))[object methodForSelector:selector];
    return invoke(object, selector);
}

static NSArray<NSDictionary *> *viewPIDs(NSArray<WKWebView *> *views, NSMutableSet<NSString *> *unavailable) {
    NSMutableArray *samples = [NSMutableArray array];
    for (WKWebView *view in views) {
        [samples addObject:@{
            @"web": @(selectorPID(view, @"_webProcessIdentifier", unavailable)),
            @"network": @(selectorPID(view.configuration.websiteDataStore, @"_networkProcessIdentifier", unavailable)),
            @"gpu": @(selectorPID(view, @"_gpuProcessIdentifier", unavailable)),
        }];
    }
    return samples;
}

// A view reports only its active processes. The UI process's WebKit
// registries independently account for cached and prewarmed activity.
// No process name or coalition member is used to enlarge the allowlist.
static NSArray<NSNumber *> *registryPIDs(NSString *name, BOOL singular, NSMutableSet<NSString *> *unavailable) {
    Class pool = [WKProcessPool class];
    SEL selector = NSSelectorFromString(name);
    if (![pool respondsToSelector:selector]) {
        [unavailable addObject:name];
        return @[];
    }
    id (*invoke)(id, SEL) = (id (*)(id, SEL))[pool methodForSelector:selector];
    id value = invoke(pool, selector);
    if (!singular && ![value isKindOfClass:[NSArray class]]) {
        [unavailable addObject:name];
        return @[];
    }
    NSArray *entries = singular ? (value ? @[value] : @[]) : value;
    NSMutableSet<NSNumber *> *pids = [NSMutableSet set];
    for (id entry in entries) {
        pid_t pid = selectorPID(entry, @"pid", unavailable);
        if (pid > 0) [pids addObject:@(pid)];
        else [unavailable addObject:name];
    }
    return [pids.allObjects sortedArrayUsingSelector:@selector(compare:)];
}

static NSDictionary<NSString *, NSArray<NSNumber *> *> *poolPIDs(NSMutableSet<NSString *> *unavailable) {
    return @{
        @"web": registryPIDs(@"_webContentProcessInfo", NO, unavailable),
        @"network": registryPIDs(@"_networkingProcessInfo", NO, unavailable),
        @"gpu": registryPIDs(@"_gpuProcessInfo", YES, unavailable),
    };
}

static NSDictionary *observe(NSArray<WKWebView *> *views, pid_t control) {
    NSMutableSet<NSString *> *unavailable = [NSMutableSet set];
    NSArray<NSDictionary *> *webKit = viewPIDs(views, unavailable);
    NSDictionary<NSString *, NSArray<NSNumber *> *> *registry = poolPIDs(unavailable);
    NSMutableSet<NSNumber *> *known = [NSMutableSet setWithObject:@(getpid())];
    BOOL requiredPIDs = YES;
    for (NSDictionary *sample in webKit) {
        if ([sample[@"web"] intValue] <= 0 || [sample[@"network"] intValue] <= 0) requiredPIDs = NO;
        for (NSNumber *pid in sample.allValues) if (pid.intValue > 0) [known addObject:pid];
    }
    for (NSArray<NSNumber *> *pids in registry.allValues) [known addObjectsFromArray:pids];
    NSMutableArray *truth = [NSMutableArray array];
    BOOL truthReads = YES;
    for (NSNumber *pid in [known.allObjects sortedArrayUsingSelector:@selector(compare:)]) {
        NSMutableDictionary *row = [usage(pid.intValue) mutableCopy];
        uint64_t ids[2];
        int err = coalitionIDs(pid.intValue, ids);
        if (err) row[@"coalition_errno"] = @(err);
        else row[@"coalitions"] = @[@(ids[0]), @(ids[1])];
        if (err || [row[@"physical_footprint_bytes"] unsignedLongLongValue] == 0) truthReads = NO;
        [truth addObject:row];
    }
    uint64_t selfIDs[2] = {0}, controlIDs[2] = {0};
    int selfError = coalitionIDs(getpid(), selfIDs), controlError = coalitionIDs(control, controlIDs);
    NSMutableDictionary *jetsam = [groupReport(1, selfIDs[1], controlIDs[1], known) mutableCopy];
    NSMutableDictionary *resource = [groupReport(0, selfIDs[0], controlIDs[0], known) mutableCopy];
    BOOL sameViews = [webKit isEqualToArray:viewPIDs(views, unavailable)];
    BOOL sameRegistry = [registry isEqualToDictionary:poolPIDs(unavailable)];
    BOOL sameControl = NO;
    uint64_t controlAfter[2] = {0};
    if (coalitionIDs(control, controlAfter) == 0) {
        sameControl = controlAfter[0] == controlIDs[0] && controlAfter[1] == controlIDs[1];
    }
    BOOL verified = requiredPIDs && truthReads && unavailable.count == 0
        && sameViews && sameRegistry && sameControl && selfError == 0 && controlError == 0;
    if (!verified) {
        for (NSMutableDictionary *group in @[jetsam, resource]) {
            [group removeObjectForKey:@"same_uid_footprint_sum_bytes"];
            group[@"supported"] = @NO;
        }
    }
    NSString *usable = @"none";
    if (verified && [jetsam[@"supported"] boolValue]) usable = @"jetsam";
    else if (verified && [resource[@"supported"] boolValue]) usable = @"resource";
    return @{@"app_pid": @(getpid()), @"runner_control_pid": @(control),
         @"self_coalition_errno": @(selfError), @"control_coalition_errno": @(controlError),
         @"webkit_pid_roles": webKit, @"webkit_pool_registry_pids": registry,
         @"webkit_pid_truth": truth, @"stable_webkit_registry": @(sameRegistry),
         @"missing_spis": [unavailable.allObjects sortedArrayUsingSelector:@selector(compare:)],
         @"verified_truth": @(verified), @"usable_for_fixture": usable,
         @"jetsam": jetsam, @"resource": resource};
}

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        if (argc != 4 || geteuid() == 0) return 2;
        signal(SIGALRM, SIG_DFL);
        alarm(40);
        NSString *output = [NSString stringWithUTF8String:argv[1]];
        NSURL *url = [NSURL URLWithString:[NSString stringWithUTF8String:argv[2]]];
        if (![url.scheme isEqualToString:@"http"] || ![url.host isEqualToString:@"127.0.0.1"] || !url.port) return 2;
        pid_t control = (pid_t)strtol(argv[3], NULL, 10);
        if (control <= 1 || control == getpid()) return 2;

        [NSApplication sharedApplication];
        [NSApp setActivationPolicy:NSApplicationActivationPolicyAccessory];
        [NSApp finishLaunching];
        WKWebsiteDataStore *store = [WKWebsiteDataStore nonPersistentDataStore];
        NSMutableArray<WKWebView *> *views = [NSMutableArray array];
        NSMutableArray<NSWindow *> *windows = [NSMutableArray array];
        __block NSUInteger ready = 0;
        __block BOOL callbackPending = NO;
        for (NSUInteger i = 0; i < 2; i++) {
            WKWebViewConfiguration *config = [[WKWebViewConfiguration alloc] init];
            config.websiteDataStore = store;
            NSRect rect = NSMakeRect(60 + 30*i, 60 + 30*i, 480, 300);
            WKWebView *view = [[WKWebView alloc] initWithFrame:rect configuration:config];
            NSWindow *window = [[NSWindow alloc] initWithContentRect:rect styleMask:NSWindowStyleMaskTitled
                                                               backing:NSBackingStoreBuffered defer:NO];
            window.contentView = view;
            [windows addObject:window];
            [views addObject:view];
            [window orderFront:nil];
            [view loadRequest:[NSURLRequest requestWithURL:url]];
        }
        NSDate *deadline = [NSDate dateWithTimeIntervalSinceNow:25];
        NSRunLoop *loop = [NSRunLoop currentRunLoop];
        while (ready < views.count && deadline.timeIntervalSinceNow > 0) {
            if (!callbackPending && !views[ready].loading) {
                callbackPending = YES;
                [views[ready] evaluateJavaScript:@"window.fixtureReady === true" completionHandler:^(id value, NSError *error) {
                    if (!error && [value isKindOfClass:[NSNumber class]] && [value boolValue]) ready++;
                    callbackPending = NO;
                }];
            }
            [loop runMode:NSDefaultRunLoopMode beforeDate:[NSDate dateWithTimeIntervalSinceNow:.10]];
        }
        NSDictionary *report = ready == 2 ? observe(views, control) : @{@"failure": @"fixture page never acknowledged", @"views_ready": @(ready)};
        NSData *json = [NSJSONSerialization dataWithJSONObject:report options:NSJSONWritingPrettyPrinted error:NULL];
        BOOL written = [json writeToFile:output atomically:YES];
        for (NSWindow *window in windows) [window orderOut:nil];
        return written && ready == 2 ? 0 : 1;
    }
}
