"""hw_test: stride — stride memory access benchmark."""

from __future__ import annotations

import os
import re

from cbench.hw_run import date, elapsed_line, numa_cases
from cbench.hw_tests import HwTest


class StrideHwTest(HwTest):
    name = "stride"
    test_class = "memory"

    _PROGRAMS = ("strid3.Opt", "strid3c.Opt", "vecop.Opt", "vecopc.Opt",
                 "cache.Opt", "cachec.Opt", "striddot.Opt", "cachedot.Opt")

    def run(self, ctx) -> None:
        binaries = ctx.available(self._PROGRAMS[:2] if ctx.small else self._PROGRAMS)
        for place, prefix in numa_cases(ctx):
            for binary in binaries:
                name = os.path.basename(binary)
                ctx.write(f"==testcase==> {place}_{name} at {date()}\n")
                with elapsed_line(ctx, name):
                    ctx.single([*prefix, binary])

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
                m = re.search(r"Elapsed Time:\s+([\d.]+)\s+minutes", line)
                if m:
                    key = f"{n}_{case}_elapsed"
                    try:
                        data[key] = max(data.get(key, 0.0), float(m.group(1)))
                    except ValueError:
                        pass

        return data
