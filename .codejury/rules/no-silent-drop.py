def a(candidates):
    # ruleid: no-silent-drop
    return [c for c in candidates if c.prompt]


def b(findings):
    # ruleid: no-silent-drop
    return list(filter(lambda f: f.ok, findings))


def c(self):
    for cand in self.candidates:
        if not cand.prompt:
            # ruleid: no-silent-drop
            continue
        print(cand)


def d(items):
    # ok: no-silent-drop
    return [i for i in items if i]
