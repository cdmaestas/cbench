"""hw_test: hpcc — single-node HPCC benchmark."""

import re
import tempfile
from pathlib import Path

from cbench import hplsizing
from cbench.hw_run import CannotRun
from cbench.hw_tests import HwTest
from cbench.templates import _templates_dir


class HpccHwTest(HwTest):
    name = "hpcc"
    test_class = "cpu"

    def run(self, ctx) -> None:
        binary = ctx.program("hpcc")
        launcher, env = ctx.mpirun(1)
        # one process: the BLAS library's threads use the other cores
        env["OMP_NUM_THREADS"] = str(ctx.cores())
        try:
            hpccinf = hplsizing.render(
                hplsizing.input_spec("hpcc"), _templates_dir(), numprocs=1, ppn=1,
                mem_per_node_mb=ctx.node_memory_mb(), factors=ctx.cfg.memory_util_factors,
            )
        except hplsizing.HplSizingError as e:
            raise CannotRun(str(e)) from e
        with tempfile.TemporaryDirectory(prefix="cbench_hpcc_") as rundir:
            Path(rundir, "hpccinf.txt").write_text(hpccinf)
            ctx.single([*launcher, binary], env=env, cwd=rundir)
            results = Path(rundir, "hpccoutf.txt")
            if results.exists():
                ctx.write(results.read_text(errors="replace"))
            else:
                ctx.error("hpcc wrote no hpccoutf.txt")

    def parse(self, lines: list[str]) -> dict:
        started = completed = False
        data: dict = {}
        n = self.name

        for line in lines:
            if "HPC Challenge Benchmark" in line:
                started = True
            elif "Begin of Summary" in line:
                completed = True

            m = re.search(r"HPL_Tflops=([\d.]+)", line)
            if m:
                data[f"{n}_hpl_gflops"] = float(m.group(1)) * 1000

            m = re.search(r"StarDGEMM_Gflops=([\d.]+)", line)
            if m:
                data[f"{n}_dgemm_gflops"] = float(m.group(1))

            m = re.search(r"PTRANS_GBs=([\d.]+)", line)
            if m:
                data[f"{n}_ptrans_gbs"] = float(m.group(1))

            m = re.search(r"StarRandomAccess_GUPs=([\d.]+)", line)
            if m:
                data[f"{n}_randomaccess_gups"] = float(m.group(1))

            m = re.search(r"StarSTREAM_Triad=([\d.]+)", line)
            if m:
                data[f"{n}_stream_triad_gbs"] = float(m.group(1))

            m = re.search(r"MPIFFT_Gflops=([\d.]+)", line)
            if m:
                data[f"{n}_fft_gflops"] = float(m.group(1))

        fail = 0 if (started and completed) else 1
        data[f"{n}_fail"] = fail
        return data
