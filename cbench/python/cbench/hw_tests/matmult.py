"""hw_test: matmult — matrix multiply benchmark."""

from __future__ import annotations

import os
import re

from cbench.hw_run import date, elapsed_line, numa_cases
from cbench.hw_tests import HwTest


class MatmultHwTest(HwTest):
    name = "matmult"
    test_class = "memory"

    def run(self, ctx) -> None:
        binaries = ctx.available(("mmc", "mmf"))
        cores = ctx.cores()
        per_socket = max(1, cores // ctx.sockets())
        repeats = 1000 if ctx.small else 5000
        cases = list(numa_cases(ctx))
        for size in (128, 256, 1024, 2048):
            for threads in dict.fromkeys((per_socket, cores)):
                for place, prefix in cases:
                    if place != "anycore" and threads > per_socket:
                        continue  # more threads than the socket has cores
                    for binary in binaries:
                        name = os.path.basename(binary)
                        ctx.write(f"==testcase==> {threads}threads_{place}_{name}{size} at {date()}\n")
                        with elapsed_line(ctx, name):
                            ctx.single([*prefix, binary, str(threads), str(max(1, repeats // size)),
                                        str(size), str(size), str(size)],
                                       env={"OMP_NUM_THREADS": str(threads)})

    def _iter_testcases(self, lines: list[str]):
        """Yield (case_name, case_lines) for each ==testcase==> block."""
        buf: list[str] = []
        case: str | None = None
        for line in lines:
            m = re.match(r"==testcase==> (\S+)\s+at\s+", line)
            if m:
                if case is not None:
                    yield case, buf
                case = m.group(1)
                buf = []
            elif case is not None:
                buf.append(line)
        if case is not None:
            yield case, buf

    def parse(self, lines: list[str]) -> dict:
        n = self.name
        data: dict = {}

        for case, case_lines in self._iter_testcases(lines):
            for line in case_lines:
                m = re.search(r"Average speedup is\s+(\S+)", line)
                if m:
                    key = f"{n}_{case}_speedup"
                    try:
                        data[key] = max(data.get(key, 0.0), float(m.group(1)))
                    except ValueError:
                        pass
                m = re.search(r"Elapsed Time:\s+([\d.]+)\s+minutes", line)
                if m:
                    key = f"{n}_{case}_elapsed"
                    try:
                        data[key] = max(data.get(key, 0.0), float(m.group(1)))
                    except ValueError:
                        pass

        return data
