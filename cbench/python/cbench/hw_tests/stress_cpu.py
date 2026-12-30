"""hw_test: stress_cpu — CPU stress test."""

import re

from cbench.hw_run import elapsed_line
from cbench.hw_tests import HwTest


class StressCpuHwTest(HwTest):
    name = "stress_cpu"
    test_class = "cpu"

    def run(self, ctx) -> None:
        binary = ctx.program("stress", system=True)
        seconds = 5 * 60 if ctx.small else ctx.cfg.nodehwtest_stress_minutes * 60
        # half the workers load the CPU and half of them memory
        workers = max(1, ctx.cores() // 2)
        vm_bytes = ctx.usable_memory_mb(0.95) * 1024 * 1024 // workers
        with elapsed_line(ctx, "Stress"):
            ctx.single([binary, "--cpu", str(workers), "--vm", str(workers), "--vm-bytes", str(vm_bytes),
                        "--timeout", str(seconds)])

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
