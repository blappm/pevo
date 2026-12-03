"""Stand-in for the rrdtool module in end-to-end runs (scaffold).

rrdtool needs the librrd system library, which test machines usually lack.
This directory goes first on PYTHONPATH for the subprocess, so
``import rrdtool`` succeeds; every call fails the way an unreadable RRD
does, and the program falls back as it would on a live system.
"""


def fetch(*args, **kwargs):
    raise RuntimeError("rrdtool stand-in: no RRD data in tests")


def lastupdate(*args, **kwargs):
    raise RuntimeError("rrdtool stand-in: no RRD data in tests")
