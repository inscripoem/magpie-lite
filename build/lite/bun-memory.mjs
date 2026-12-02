// Optional diagnostic preload. It writes counters only to an explicit path;
// never enable it for performance comparisons without declaring instrumentation.
import { appendFileSync } from "node:fs";
import { heapStats } from "bun:jsc";

const destination = process.env.LITE_BUN_MEMORY_LOG;
if (destination) {
  const record = (event, detailed = false) => {
    const h = detailed ? heapStats() : null;
    appendFileSync(destination, JSON.stringify({
      event, pid: process.pid, uptime: process.uptime(),
      memory: process.memoryUsage(),
      heap: h ? {
        size: h.heapSize, capacity: h.heapCapacity, extraMemory: h.extraMemorySize,
        objects: h.objectCount, protectedObjects: h.protectedObjectCount,
      } : undefined,
      allocator: h ? {
        committed: h.mimalloc?.committed?.current,
        reserved: h.mimalloc?.reserved?.current,
        rss: h.mimalloc?.process?.rss_current,
      } : undefined,
    }) + "\n");
  };
  const forceAt = Number(process.env.LITE_BUN_FORCE_GC_AFTER_MS) || 0;
  let forced = false;
  const timer = setInterval(() => {
    record("sample");
    if (!forced && forceAt > 0 && process.uptime() * 1000 >= forceAt) {
      forced = true;
      record("before-forced-gc");
      Bun.gc(true);
      record("after-forced-gc", true);
    }
  }, 500);
  timer.unref();
}
