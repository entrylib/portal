"""Moved to the entrylib-pages package (entrylib_pages.page_css), shared by the portal and `claimset preview` (design
§7.1): this name is that module, so that the portal's imports keep working."""
import sys

from entrylib_pages import page_css as _moved

from . import pages_format  # noqa: F401 - the claimset format the pages are drawn with

sys.modules[__name__] = _moved
