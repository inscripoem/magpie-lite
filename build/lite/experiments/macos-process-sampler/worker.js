// Actual Bun process for observer validation. No providers, packages, or network.
import { closeSync, writeSync } from "node:fs";

const fd = Number(process.env.MAGPIE_LITE_SAMPLER_READY_FD);
if (!Number.isInteger(fd) || fd < 3) throw new Error("missing private ready descriptor");
if (writeSync(fd, "ready\n") !== 6) throw new Error("incomplete ready response");
closeSync(fd);
setInterval(() => {}, 1000);
