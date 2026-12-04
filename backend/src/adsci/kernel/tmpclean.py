"""Run as a sandbox user when its kernel is released: delete what that user left in the shared temp
directories, so nothing of one session waits there for the next session that gets the same user.

    sudo -n -u kernel3 python -I -m adsci.kernel.tmpclean
"""

from __future__ import annotations

import os
import stat

SHARED_TEMP = ("/tmp", "/var/tmp", "/dev/shm")


def remove_own(top: str, uid: int) -> int:
    """Delete every file, link and (emptied) directory under ``top`` owned by ``uid``; returns how many.
    Never follows links or leaves ``top``'s filesystem; what this user can't read or remove is skipped."""
    try:
        dev = os.lstat(top).st_dev
    except OSError:
        return 0
    removed = 0
    for _root, dirs, files, root_fd in os.fwalk(top, topdown=False):
        for name in files + dirs:
            try:
                st = os.lstat(name, dir_fd=root_fd)
                if st.st_uid != uid or st.st_dev != dev:
                    continue
                if stat.S_ISDIR(st.st_mode):
                    os.rmdir(name, dir_fd=root_fd)
                else:
                    os.unlink(name, dir_fd=root_fd)
                removed += 1
            except OSError:
                continue
    return removed


def main() -> None:
    uid = os.getuid()
    if uid == 0:
        raise SystemExit("refusing to run as root")
    for top in SHARED_TEMP:
        remove_own(top, uid)


if __name__ == "__main__":
    main()
