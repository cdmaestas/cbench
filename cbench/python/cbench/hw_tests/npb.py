"""hw_test: npb — single-node NAS Parallel Benchmarks."""

import re

from cbench.hw_run import CannotRun, date
from cbench.hw_tests import HwTest


class NpbHwTest(HwTest):
    name = "npb"
    test_class = "cpu"

    def run(self, ctx) -> None:
        """One process per kernel, from the serial builds in bin/npb, else from the MPI
        ones `cbench build` makes, which also run as a single process."""
        kernels = sorted((ctx.bindir / "npb").glob("*.[ABCDSW]")) or sorted(ctx.bindir.glob("*.[ABCDSW].x"))
        if not ctx.cfg.nodehwtest_npb_longjobs:  # a class D kernel can take most of a day
            kernels = [k for k in kernels if not re.search(r"\.D(\.x)?$", k.name)]
        if not kernels:
            raise CannotRun(f"no NPB programs to run in {ctx.bindir}/npb or {ctx.bindir}")
        for kernel in kernels:
            ctx.write(f"====> {kernel.name} , {date()}\n")
            ctx.single([str(kernel)])
        ctx.write("====> endofnpb\n")

    def parse(self, lines: list[str]) -> dict:
        data: dict = {}
        test = None
        mops_tmp = None
        error = 0
        started = verified = 0

        for line in lines:
            m = re.match(r"====> (\S+)", line)
            if m:
                # flush previous test
                if test is not None and mops_tmp is not None:
                    data[test] = mops_tmp
                test = f"{self.name}_{m.group(1).replace('.', '')}"
                mops_tmp = None
                started += m.group(1) != "endofnpb"

            m = re.search(r"Mop/s total\s+=\s+([\d.]+)", line)
            if m:
                mops_tmp = float(m.group(1))

            m = re.search(r"Verification\s+=\s+(\S+)", line)
            if m:
                verified += 1
                status = m.group(1).upper()
                if status != "SUCCESSFUL":
                    error = 1

        # flush last test
        if test is not None and mops_tmp is not None:
            data[test] = mops_tmp

        data[f"{self.name}_error"] = error
        # Every benchmark that ran to its end prints a verdict, and one has to have run.
        data[f"{self.name}_incomplete"] = int(verified < max(started, 1))
        return data
