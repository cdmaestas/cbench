"""hw_test: ibport — InfiniBand port diagnostics."""

import subprocess

from cbench.hw_tests import HwTest


class IbportHwTest(HwTest):
    name = "ibport"
    test_class = "thunderbird"

    _SCRIPTS = "/apps/contrib"
    _TIMEOUT = 30        # seconds for one script
    _WAIT_FOR_UP = 600   # seconds for the port to come up

    def _script(self, ctx, name: str) -> str:
        try:
            return ctx.single([f"{self._SCRIPTS}/{name}", ctx.hostname], timeout=self._TIMEOUT)
        except subprocess.TimeoutExpired:
            ctx.error(f"{name} still ran after {self._TIMEOUT} seconds")
            return ""

    def _port(self, ctx) -> tuple[bool, str]:
        """Whether the port is up/up, and the state it is in."""
        state = ""
        for line in self._script(ctx, "check_node_ib_port.sh").splitlines():
            if "iblsw" in line:
                state = " ".join(line.split()[3:5])
        return state == "up up", state or "unknown"

    def run(self, ctx) -> None:
        """Pass when the port comes up and then goes down. It is left down."""
        if self.name in ctx.once:
            ctx.write(f"STATUS: {self.name} already run once...skipping\n")
            return
        ctx.once.add(self.name)
        up, state = self._port(ctx)
        if up:
            ctx.write("STATUS: IB port was UP/UP in initial check\n")
        else:
            ctx.write(f"STATUS: IB port was not UP/UP in initial check: {state}\n")
            self._script(ctx, "upport-node.sh")
            for _ in range(self._WAIT_FOR_UP // 20):
                ctx.sleep(20)
                up, state = self._port(ctx)
                if up:
                    ctx.write("STATUS: IB port went UP/UP after upporting\n")
                    break
                ctx.write(f"STATUS: IB port failed to go UP/UP after upporting: {state}\n")
        for _ in range(3):
            self._script(ctx, "downport-node.sh")
            ctx.sleep(15)
            still_up, state = self._port(ctx)
            if not still_up:
                break
        # an unknown state is not proof that the port went down
        down = not still_up and state != "unknown"
        if down:
            ctx.write("STATUS: IB port went DOWN/DOWN after downporting\n")
        else:
            ctx.write(f"STATUS: IB port failed to DOWN/DOWN after downporting: {state}\n")
        ctx.write(f"RESULT: {'PASSED' if up and down else 'FAILED'}\n")

    def parse(self, lines: list[str]) -> dict:
        n = self.name
        result: dict = {}
        for line in lines:
            if "RESULT" in line:
                if "PASSED" in line:
                    result[f"{n}_fail"] = 0
                elif "FAILED" in line:
                    result[f"{n}_fail"] = 1
        # With --iterations, the module only says it is skipping after the first one.
        if result or not any("already run once" in line for line in lines):
            result[f"{n}_incomplete"] = int(not result)
        return result
