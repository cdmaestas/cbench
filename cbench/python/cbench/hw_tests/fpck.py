"""hw_test: fpck — floating point check."""

import re

from cbench.hw_tests import HwTest, per_cpu_runs


class FpckHwTest(HwTest):
    name = "fpck"
    test_class = "cpu"

    def run(self, ctx) -> None:
        binary = ctx.program("fpck")
        mb = ctx.usable_memory_mb(per_cpu=True)
        for _ in range(2):
            ctx.per_cpu([binary, "-c", str(mb)])

    def parse(self, lines: list[str]) -> dict:
        runs = per_cpu_runs(lines)
        fail = max((sum("FAIL" in ln for cpu in run for ln in cpu) for run in runs), default=0)
        # fpck ends with a summary, " test 1 PASS" or " test 1 pass 7", for each check.
        finished = bool(runs) and all(
            any(re.search(r"test \d+ (PASS|pass \d+)", ln) for ln in cpu) for run in runs for cpu in run
        )
        return {
            f"{self.name}_fail": fail,
            f"{self.name}_incomplete": int(not finished),
        }
