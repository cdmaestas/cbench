"""hw_test: iozone — I/O throughput benchmark."""

import re
import shutil
import tempfile

from cbench.hw_run import CannotRun
from cbench.hw_tests import HwTest


class IozoneHwTest(HwTest):
    name = "iozone"
    test_class = "disk"

    def run(self, ctx) -> None:
        binary = ctx.program("iozone", system=True)
        targets = ctx.local_filesystems()
        if not targets:
            raise CannotRun("no writable local filesystem to test")
        # Write more than the node's memory in total, so caching can't help
        size = 64 if ctx.small else int(ctx.total_memory_kb() / 1024 * 1.25) // len(targets)
        size = min(ctx.capped_mb(path, size) for path in targets)
        if size < 1:
            raise CannotRun(f"no free space on {', '.join(targets)}")
        dirs = []
        try:
            for path in targets:
                dirs.append(tempfile.mkdtemp(prefix="cbench_iozone_", dir=path))
            ctx.write("====> iozone\n")
            ctx.single([binary, "-i", "0", "-i", "1", "-i", "2", "-I", "-e", "-T", "-K", "-r", "1m",
                        "-s", f"{size}m", "-t", str(len(dirs)), "-F", *(f"{d}/iozone.dat" for d in dirs)])
            ctx.write("====> endofiozone\n")
        finally:
            for d in dirs:
                shutil.rmtree(d)

    def parse(self, lines: list[str]) -> dict:
        read = write = rread = rwrite = 0.0
        for line in lines:
            # "Parent sees throughput for N random writers = X KB/sec"
            m = re.search(r"Parent sees throughput for.* random writers\s+=\s+([\d.]+)", line)
            if m:
                rwrite = max(float(m.group(1)) / 1000, rwrite)
            m = re.search(r"Parent sees throughput for.* random readers\s+=\s+([\d.]+)", line)
            if m:
                rread = max(float(m.group(1)) / 1000, rread)
            m = re.search(r"Parent sees throughput for.* writers\s+=\s+([\d.]+)", line)
            if m:
                write = max(float(m.group(1)) / 1000, write)
            m = re.search(r"Parent sees throughput for.* readers\s+=\s+([\d.]+)", line)
            if m:
                read = max(float(m.group(1)) / 1000, read)
        n = self.name
        return {
            f"{n}_read": read,
            f"{n}_write": write,
            f"{n}_randomread": rread,
            f"{n}_randomwrite": rwrite,
        }
