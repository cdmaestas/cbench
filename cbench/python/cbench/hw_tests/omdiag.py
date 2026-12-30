"""hw_test: omdiag — Dell OpenManage diagnostics."""

from __future__ import annotations

import re
import subprocess
import tempfile

from cbench.hw_run import CannotRun
from cbench.hw_tests import HwTest


class OmdiagHwTest(HwTest):
    name = "omdiag"
    test_class = "dell"

    def run(self, ctx) -> None:
        try:
            binary = ctx.program("omdiag", system=True)
        except CannotRun:
            ctx.write("ERROR: could not locate the omdiag binary!\n")
            ctx.problems.append("omdiag: could not locate the omdiag binary")
            return
        # omdiag leaves Java error logs in its working directory
        with tempfile.TemporaryDirectory(prefix="cbench_omdiag_") as rundir:
            for group in ("chassis", "system"):
                for test in ("cmos", "pci", "network", "memory"):
                    ctx.write(f"====> {group} {test}\n")
                    try:
                        ctx.single([binary, group, test, "passes=1"], cwd=rundir, timeout=30 * 60)
                    except subprocess.TimeoutExpired:  # it hangs a lot
                        ctx.write("omdiag killed by alarm\n")
                        ctx.problems.append(f"omdiag: {group} {test} hung")
                    ctx.sleep(2)
        ctx.write("====> endofomdiag\n")

    def parse(self, lines: list[str]) -> dict:
        n = self.name
        data: dict = {}
        testkey: str | None = None

        for line in lines:
            if re.search(r"====> process ", line):
                continue

            m = re.match(r"====>\s+(\S+)\s+(\S+)\s*", line)
            if m:
                testkey = f"{n}_{m.group(1)}_{m.group(2)}_fail"
                data[testkey] = 0
                data.setdefault(f"{n}_hung", 0)
                data.setdefault(f"{n}_notloaded", 0)
                data.setdefault(f"{n}_notworking", 0)
                continue

            # Note: the original Perl regex [Failed] is a character class
            # matching any single char from {F,a,i,l,e,d} — ported faithfully.
            if testkey and re.search(r"Result\s+:\s+[Failed]", line):
                data[testkey] = data.get(testkey, 0) + 1
            elif "could not locate the omdiag binary" in line:
                data[f"{n}_notloaded"] = 1
            elif "killed by alarm" in line:
                data[f"{n}_hung"] = data.get(f"{n}_hung", 0) + 1
            elif "Error! Invalid XSL path" in line:
                data[f"{n}_notworking"] = 1

        return data
