-- Published claimsets are entries (design §2, principle 8): the table of them, the submitter's "new entry" flag and the
-- indexes are renamed. Nothing else changes: the published files in versions.file keep their own shape (a file of
-- claimset v0.46 or earlier has `paper`, a later one `study` and `entry`), and the code reads both.
ALTER TABLE papers RENAME TO entries;
ALTER INDEX papers_pkey RENAME TO entries_pkey;
ALTER INDEX papers_url_key_key RENAME TO entries_url_key_key;
ALTER INDEX papers_folder_key RENAME TO entries_folder_key;
ALTER INDEX papers_search RENAME TO entries_search;
ALTER INDEX papers_guarantors RENAME TO entries_guarantors;
ALTER INDEX papers_source_doi RENAME TO entries_source_doi;
ALTER INDEX papers_area RENAME TO entries_area;
ALTER TABLE submissions RENAME COLUMN new_paper TO new_entry;
