// Inspect only the window of the already-known fixture process.
#import <Foundation/Foundation.h>
#import <CoreGraphics/CoreGraphics.h>
#include <errno.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        if (argc != 2) return 2;
        errno = 0;
        char *end = NULL;
        long requested = strtol(argv[1], &end, 10);
        if (errno || !end || *end || requested <= 0 || requested > INT_MAX) return 2;
        NSArray *windows = CFBridgingRelease(CGWindowListCopyWindowInfo(
            kCGWindowListOptionOnScreenOnly | kCGWindowListExcludeDesktopElements, kCGNullWindowID));
        if (!windows) return 2;
        NSMutableArray *owned = [NSMutableArray array];
        for (NSDictionary *window in windows) {
            if ([window[(__bridge id)kCGWindowOwnerPID] intValue] != requested
                || [window[(__bridge id)kCGWindowLayer] intValue] != 0
                || ![window[(__bridge id)kCGWindowIsOnscreen] boolValue]) continue;
            NSDictionary *bounds = window[(__bridge id)kCGWindowBounds];
            if ([bounds[@"Width"] doubleValue] < 100 || [bounds[@"Height"] doubleValue] < 100) continue;
            [owned addObject:@{
                @"window_id": window[(__bridge id)kCGWindowNumber],
                @"bounds": bounds,
                @"onscreen": @YES,
            }];
        }
        NSDictionary *result = @{@"pid": @(requested), @"visible_windows": owned};
        NSData *json = [NSJSONSerialization dataWithJSONObject:result options:NSJSONWritingSortedKeys error:NULL];
        if (!json) return 2;
        fwrite(json.bytes, 1, json.length, stdout);
        fputc('\n', stdout);
        return owned.count == 1 ? 0 : 1;
    }
}
