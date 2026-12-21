"""EntryLib: the portal where claimsets become entries."""

__version__ = "0.38.0"

#: The oldest claimset package the portal works with. There is no upper bound: newer releases are expected to
#: accept everything older ones accepted.
MIN_CLAIMSET = "0.51.4"                  # study_planning_dir: the guides from their repository

#: The oldest version of the Claimset specification EntryLib takes in a submission or correction (design §4.2; decided
#: 8 December 2026). It is never lowered: what a version retires for new files (review and qualitative 0.1, retired
#: in v0.49) stays retired. Published entries stay valid in their own versions.
MIN_SUBMISSION_VERSION = "0.49"


def claimset_ok(version):
    """True if the installed claimset package is at least MIN_CLAIMSET."""
    def parts(v):
        return tuple(int(x) for x in v.split("+")[0].split(".")[:3] if x.isdigit())
    return parts(version) >= parts(MIN_CLAIMSET)
