"""Where a claimset file keeps its study and its entry (design §2, principle 8): the objects the portal writes the
platform's fields into. A file of claimset v0.46 or earlier has one `paper` object; from v0.47 it has `study` and
`entry` (claimset spec v0.47 §3.1). Reading either shape is the claimset package's (`claimset.validate.study_of`,
`entry_of`); writing into a file is the platform's, here."""


def writable(doc):
    """(study, entry): the dicts inside `doc` to write the platform's fields into. Both are `paper` in a file of v0.46
    or earlier; from v0.47, `study` and `entry`, which is made when the submission has none."""
    if isinstance(doc.get("paper"), dict):
        return doc["paper"], doc["paper"]
    study = doc.setdefault("study", {})
    entry = doc.setdefault("entry", {})
    return study, entry


def fields(doc):
    """The study's fields and the entry's as one dict, for code that shows them (a copy: write with `writable`)."""
    from claimset.validate import entry_of, study_of
    return {**study_of(doc), **entry_of(doc)}
