def status_check(status):
    # ruleid: no-closed-set-strings
    if status == "violation":
        return True
    # ruleid: no-closed-set-strings
    if status != "ok":
        return False
    return True


def backend_check(backend):
    # ruleid: no-closed-set-strings
    return backend in ("none", "host")


def verdict_check(verdict):
    # ruleid: no-closed-set-strings
    match verdict:
        case "uncertain":
            return None
        case _:
            return verdict


def level_check(level, external_level):
    # ok: no-closed-set-strings
    return level == external_level


def count_check(count):
    # ok: no-closed-set-strings
    return count == 3


def exit_code_check(code):
    # ok: no-closed-set-strings
    match code:
        case 0:
            return "ok"
        case _:
            return "error"
