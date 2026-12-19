# ruleid: no-ephemeral-references
# see spec §4.4
x = 1
# ruleid: no-ephemeral-references
y = 2  # Ruling from Task 5: keep the trailing tab
# ruleid: no-ephemeral-references
# as discussed in the last session, retry once
# ok: no-ephemeral-references
plan = 3
# ok: no-ephemeral-references
# git ends the header with a tab when the name contains a space


def f():
    # ruleid: no-ephemeral-references
    """Implements phase 2 of the design doc."""
    # ok: no-ephemeral-references
    return "spec"
