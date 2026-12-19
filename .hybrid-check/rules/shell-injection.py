import os
import subprocess


def bad(path, cmd):
    # ruleid: shell-injection
    subprocess.run(cmd, shell=True)
    # ruleid: shell-injection
    subprocess.run(f"ruff {path}")
    # ruleid: shell-injection
    subprocess.run("ruff " + path)
    # ruleid: shell-injection
    subprocess.run("ruff {}".format(path).split())
    # ruleid: shell-injection
    os.system("ls")


def good(argv):
    # ok: shell-injection
    subprocess.run(argv, capture_output=True, check=False)
