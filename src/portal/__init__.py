"""EntryLib: the portal where claimsets become entries."""

__version__ = "0.41.1"

#: The oldest claimset package the portal works with. There is no upper bound: newer releases are expected to
#: accept everything older ones accepted.
MIN_CLAIMSET = "0.60.0"                  # the format's baseline (claimset §2.6): files of v0.60, and of earlier
                                         # versions through its legacy reader

#: The oldest version of the Claimset specification EntryLib takes in a submission or correction (design §4.2): the
#: format's baseline, v0.60 (decided 26 December 2026), before which the claimset package checks no file. It is
#: never lowered. Published entries stay valid in their own versions, and are read as they were published.
MIN_SUBMISSION_VERSION = "0.60"


def claimset_ok(version):
    """True if the installed claimset package is at least MIN_CLAIMSET."""
    def parts(v):
        return tuple(int(x) for x in v.split("+")[0].split(".")[:3] if x.isdigit())
    return parts(version) >= parts(MIN_CLAIMSET)
