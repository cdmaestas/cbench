"""hw_test: ctcs_memtst — CTCS memory test."""

from cbench.hw_tests import HwTest, per_cpu_runs


class CtcsMemtstHwTest(HwTest):
    name = "ctcs_memtst"
    test_class = "memory"

    def run(self, ctx) -> None:
        binary = ctx.program("memtst")
        mb = ctx.usable_memory_mb(per_cpu=True)
        for _ in range(2):
            ctx.per_cpu([binary, "-12345", "-c", str(mb), "-n", "1", "-f", "16"])
            ctx.sleep(10)

    def parse(self, lines: list[str]) -> dict:
        runs = per_cpu_runs(lines)
        fail = max((sum("Failure" in ln for cpu in run for ln in cpu) for run in runs), default=0)
        # memtst prints "OK." last, and only if every pattern passed.
        finished = bool(runs) and all(any("OK." in ln for ln in cpu) for run in runs for cpu in run)
        return {
            f"{self.name}_fail": fail,
            f"{self.name}_incomplete": int(not finished),
        }
