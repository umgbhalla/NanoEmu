"""Require a filesystem clone. Never expand a 15 GiB sparse template."""
import ctypes
import os
import sys


def clone(src, dst):
    if sys.platform == "darwin":
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.clonefile(os.fsencode(src), os.fsencode(dst), 0):
            error = ctypes.get_errno()
            raise OSError(error, os.strerror(error), dst)
    else:
        import fcntl
        with open(src, "rb") as source, open(dst, "xb") as target:
            fcntl.ioctl(target, fcntl.FICLONE, source.fileno())


if __name__ == "__main__":
    clone(*sys.argv[1:])
