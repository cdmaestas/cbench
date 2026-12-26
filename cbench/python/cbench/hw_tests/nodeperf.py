"""hw_test parser: nodeperf — single-node DGEMM performance."""

import re
from cbench.hw_tests import HwTest


class NodeperfHwTest(HwTest):
    name = "nodeperf"
    test_class = "cpu"

    def parse(self, lines: list[str]) -> dict:
        mflops = -10.0
        mflops_taskset = 0.0
        mflops_tmp = 0.0
        error = 0
        started = measured = 0
        has_rate = False  # since the last "====>"

        for line in lines:
            if line.startswith("====> "):
                if "TASKSET" in line:
                    mflops_taskset = max(mflops_taskset, mflops_tmp)
                else:
                    mflops = max(mflops, mflops_tmp)
                mflops_tmp = 0.0
                started += "endofnodeperf" not in line
                has_rate = False
            else:
                m = re.search(
                    r"\(0 of 1\):\s+\S+\s+lda=\s*\d+\s+ldb=\s*\d+\s+ldc=\s*\d+\s+\d+\s+\d+\s+\d+\s+([\d.]+)",
                    line,
                )
                if m:
                    mflops_tmp = float(m.group(1))
                    measured += not has_rate
                    has_rate = True
                # A good run prints "Number of errors found=0 Total Error detected=0".
                m = re.search(r"Number of errors found=(\d+)", line)
                if int(m.group(1)) if m else re.search(r"error", line, re.IGNORECASE):
                    error = 1

        # flush last
        mflops = max(mflops, mflops_tmp)

        n = self.name
        data: dict = {
            f"{n}_mflops": mflops,
            f"{n}_error": error,
            f"{n}_incomplete": int(measured < max(started, 1)),
        }
        if mflops_taskset > 0:
            data[f"{n}_mflops_taskset"] = mflops_taskset
        return data
