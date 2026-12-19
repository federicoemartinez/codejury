import subprocess


def a(argv):
    proc = subprocess.run(argv, capture_output=True, check=False)
    # ruleid: exit-code-as-failure
    if proc.returncode != 0:
        raise RuntimeError
    # ruleid: exit-code-as-failure
    subprocess.run(argv, check=True)
    # ok: exit-code-as-failure
    return subprocess.run(argv, capture_output=True, check=False).stdout
