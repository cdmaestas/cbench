"""hw_test parser: memtester — memory tester."""

import re
from cbench.hw_tests import HwTest


class MemtesterHwTest(HwTest):
    name = "memtester"
    test_class = "memory"

    def parse(self, lines: list[str]) -> dict:
        fail = 0
        error = 0
        loop = 0
        elapsed = -1.0
        # node_hw_test runs one memtester per CPU, each between begin/end marks.
        # Every one of them has to print "Done."; one that was killed does not.
        processes = 0
        finished = 0

        for line in lines:
            if re.search(r"====> process \d+/\d+ begin", line):
                processes += 1
            # memtester 4.x prints "FAILURE: 0x.. != 0x.. at offset ..", never "FAILED"
            if re.search(r"FAILURE|FAILED", line):
                fail = 1
            if re.search(r"\bDone\.", line):
                finished += 1
            # node_hw_test could not run it, e.g. the memlock limit is too low
            if line.startswith("ERROR:"):
                error = 1
            m = re.search(r"Elapsed Time:\s+([\d.]+)\s+minutes", line)
            if m:
                elapsed = float(m.group(1))
            m = re.search(r"Loop\s+(\d+)", line)
            if m:
                loop = int(m.group(1))

        # No proof that it finished means it did not. A refused run is an error
        # instead: it never started.
        incomplete = int(finished < max(processes, 1) and not (error and processes == 0))

        n = self.name
        data: dict = {
            f"{n}_fail": fail,
            f"{n}_incomplete": incomplete,
            f"{n}_error": error,
        }
        if elapsed != -1.0:
            data[f"{n}_elapsed_minutes"] = elapsed
        if loop:
            data[f"{n}_loops"] = loop
        return data
