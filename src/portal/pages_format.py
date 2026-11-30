"""The claimset format the paper's pages are drawn with (design §7.1): entrylib-pages imports no claimset code, so the
portal gives it `claimset.pages.FORMAT` (how values are written, the verifiability the platform computes, subfield
names) once, on import. Every module of the pages here imports this one first."""
import entrylib_pages
from claimset.pages import FORMAT

entrylib_pages.use(FORMAT)
