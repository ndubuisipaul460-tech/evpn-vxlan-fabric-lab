import json
import shutil
import subprocess
import time

import pytest

PROJECT = "evpn"
ROUTERS = ["spine1", "spine2", "leaf1", "leaf2"]


def docker():
    exe = shutil.which("docker")
    if not exe:
        pytest.skip("docker CLI not found")
    return exe


def sh(container, *cmd, check=False, timeout=30):
    """Run a command in a lab container, return CompletedProcess."""
    return subprocess.run([docker(), "exec", f"{PROJECT}-{container}-1", *cmd],
                          capture_output=True, text=True, timeout=timeout, check=check)


def vtysh_json(router, command):
    out = sh(router, "vtysh", "-c", f"{command} json", check=True).stdout
    return json.loads(out)


def ping(src, dst, count=3, size=None, df=False):
    cmd = ["ping", "-c", str(count), "-W", "2"]
    if size is not None:
        cmd += ["-s", str(size)]
    if df:
        cmd += ["-M", "do"]
    return sh(src, *cmd, dst).returncode == 0


def wait_for(check, timeout=90, interval=3, what="condition"):
    end = time.time() + timeout
    last = None
    while time.time() < end:
        try:
            if check():
                return True
        except Exception as exc:  # router still starting
            last = exc
        time.sleep(interval)
    pytest.fail(f"timed out after {timeout}s waiting for {what} (last error: {last})")


def mac_of(host):
    return sh(host, "cat", "/sys/class/net/eth0/address", check=True).stdout.strip()


def docker_cmd(*args):
    return subprocess.run([docker(), *args], capture_output=True, text=True, check=True)
