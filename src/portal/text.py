"""Moved to the entrylib-pages package (entrylib_pages.text), shared by the portal and `claimset preview` (design
§7.1): this name is that module, so that the portal's imports keep working."""
import sys

from entrylib_pages import text as _moved

sys.modules[__name__] = _moved
