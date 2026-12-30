"""hw_test: stress_disk — disk stress test."""

import re
import tempfile

from cbench.hw_run import CannotRun, elapsed_line
from cbench.hw_tests import HwTest


class StressDiskHwTest(HwTest):
    name = "stress_disk"
    test_class = "disk"

    _HDD_MB = 1024  # what stress writes per --hdd worker

    def run(self, ctx) -> None:
        binary = ctx.program("stress", system=True)
        targets = ctx.local_filesystems()
        if not targets:
            raise CannotRun("no writable local filesystem to test")
        seconds = 5 * 60 if ctx.small else 30 * 60
        workers = max(1, ctx.cores() // 2)
        mb = ctx.capped_mb(targets[0], self._HDD_MB * workers) // workers
        if mb < 1:
            raise CannotRun(f"no free space on {targets[0]}")
        with tempfile.TemporaryDirectory(prefix="cbench_stress_", dir=targets[0]) as rundir, \
                elapsed_line(ctx, "Stress"):
            ctx.single([binary, "--io", str(workers), "--timeout", str(seconds), "--hdd", str(workers),
                        "--hdd-bytes", f"{mb}M"], cwd=rundir)

    def parse(self, lines: list[str]) -> dict:
        elapsed = -1.0
        fail = 1
        for line in lines:
            m = re.search(r"Stress Elapsed Time:\s+([\d.]+)\s+minutes", line)
            if m:
                elapsed = float(m.group(1))
            if re.search(r"stress: info: \[\d+\] successful run completed", line):
                fail = 0
        n = self.name
        data: dict = {f"{n}_fail": fail}
        if elapsed != -1.0:
            data[f"{n}_minutes"] = elapsed
        return data
