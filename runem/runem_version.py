from packaging.version import Version

from runem.__version__ import __version__


def get_runem_version() -> Version:
    """Returns the Version object representing runem's current version."""
    return Version(__version__)
