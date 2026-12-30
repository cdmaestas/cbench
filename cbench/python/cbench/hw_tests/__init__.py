"""Cbench hw_test module registry.

Each module exposes an HwTest subclass with:
  - name: str                      (short name, e.g. "cpuinfo")
  - test_class: str                ("cpu", "memory", "disk", ...)
  - run(ctx: cbench.hw_run.HwRun)  run the test, writing its output to ctx
  - parse(lines: list[str]) -> dict[str, float | str]
"""

from __future__ import annotations

import re
from typing import ClassVar

REGISTRY: dict[str, type[HwTest]] = {}


class HwTest:
    name: ClassVar[str] = ""
    test_class: ClassVar[str] = ""

    def __init_subclass__(cls, **kwargs: object) -> None:
        super().__init_subclass__(**kwargs)
        if cls.name:
            REGISTRY[cls.name] = cls

    @classmethod
    def can_run(cls) -> bool:
        """False for a test that only has a parser."""
        return cls.run is not HwTest.run

    def run(self, ctx) -> None:
        raise NotImplementedError(f"{self.name} only has a parser")

    def parse(self, lines: list[str]) -> dict[str, float | str]:
        return {}


def per_cpu_runs(lines: list[str]) -> list[list[list[str]]]:
    """Split what run_process_per_cpu in cbench.pl wrote: for each time the test was
    started, the output of each CPU's process.

    A process that printed nothing gets no "process i/N" marks at all, so only N shows
    that it is missing. It is an empty list here.
    """
    runs: list[list[list[str]]] = []
    cpu = 0
    for line in lines:
        m = re.search(r"====> process (\d+)/(\d+) (begin|end)", line)
        if m is None:
            if cpu:
                runs[-1][cpu - 1].append(line)
        elif m.group(3) == "begin":
            previous, cpu, total = cpu, int(m.group(1)), int(m.group(2))
            if cpu <= previous or not runs or len(runs[-1]) != total:
                runs.append([[] for _ in range(total)])
    return runs


# Import all modules so they register themselves.
from cbench.hw_tests import (  # noqa: E402, F401
    cpuinfo,
    meminfo,
    streams,
    stream2,
    stress_cpu,
    stress_disk,
    iozone,
    hpcc,
    npb,
    xhpl,
    xhpl2,
    nodeperf,
    memtester,
    dmidecode,
    cachebench,
    ctcs_memtst,
    fpck,
    ibport,
    idle,
    matmult,
    mpqc,
    numa_gpu,
    numa_mem,
    omdiag,
    psnap,
    stride,
    topspin,
    fio,
)


def get_hw_test(name: str) -> HwTest | None:
    cls = REGISTRY.get(name)
    return cls() if cls else None
