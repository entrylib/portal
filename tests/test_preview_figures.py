"""The preview's figures (design §4.2): a figure the package holds is served from the stored package while the
submission is pending, by the consent link or the guarantor's session, and only when it is an image by its name and its
content; a figure of an earlier version is shown from where it is published."""

import json
import struct
import zlib

from claimset.package import build
from publishing import example
from test_confirm import signed_in
from test_consent import submit as submit_json

from portal import previews


def png():
    """A real 1x1 PNG."""
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00")) + chunk(b"IEND", b""))


def with_figure(tmp_path):
    """The example, its evidence shown by a figure the package holds, and a file named like an image that is not one."""
    doc = example()
    doc["artefacts"] += [
        {"id": "A9", "kind": "figure", "function": "data_plot", "uri": "files/fig.png", "licence": "CC-BY-4.0",
         "availability": {"level": "public"}, "description": "The results, drawn."},
        {"id": "A10", "kind": "figure", "function": "data_plot", "uri": "files/fake.png", "licence": "CC-BY-4.0",
         "availability": {"level": "public"}, "description": "Not an image."}]
    c2 = next(c for c in doc["claims"] if c["id"] == "C2")
    c2["support"][0]["artefacts"] += ["A9", "A10"]                      # figures named in the support that cites E1
    (tmp_path / "files").mkdir()
    (tmp_path / "files" / "fig.png").write_bytes(png())
    (tmp_path / "files" / "fake.png").write_text("<html>not an image</html>")
    path = tmp_path / "paper.claimset.json"
    path.write_text(json.dumps(doc))
    zip_path = tmp_path / "paper.zip"
    build(str(path), str(zip_path))
    return zip_path


def submit_package(c, zip_path):
    r = c.post("/api/submissions", content=zip_path.read_bytes(), headers={"Content-Type": "application/zip"})
    assert r.status_code == 201, r.text
    out = r.json()
    return out, out["consent"][0]["consent_url"].rsplit("/", 1)[-1]


def test_the_package_lists_its_images(tmp_path):
    zip_path = with_figure(tmp_path)
    assert previews.package_images(zip_path) == {"files/fig.png", "files/fake.png"}       # by name
    assert previews.package_image(zip_path, "files/fig.png") == (png(), "image/png")
    assert previews.package_image(zip_path, "files/fake.png") is None                     # not by content
    for rel in ("../bagit.txt", "files/../files/fig.png", "/files/fig.png", "files/none.png", "bagit.txt"):
        assert previews.package_image(zip_path, rel) is None
    assert previews.package_images(tmp_path / "paper.claimset.json") == set()             # a claimset alone


def test_the_consent_page_shows_the_package_figures(app_client, tmp_path):
    out, token = submit_package(app_client, with_figure(tmp_path))
    page = app_client.get(f"/consent/{token}").text
    assert f'src="/consent/{token}/files/files/fig.png"' in page
    r = app_client.get(f"/consent/{token}/files/files/fig.png")
    assert r.status_code == 200 and r.content == png() and r.headers["content-type"] == "image/png"
    assert r.headers["x-content-type-options"] == "nosniff" and "sandbox" in r.headers["content-security-policy"]
    assert app_client.get(f"/consent/{token}/files/files/fake.png").status_code == 404
    assert app_client.get(f"/consent/{token}/files/bagit.txt").status_code == 404
    assert app_client.get("/consent/unknown/files/files/fig.png").status_code == 404
    # the session's preview, from Your submissions, shows them from its own address
    url = f"/submissions/{out['id']}/preview"
    assert app_client.get(f"{url}/files/files/fig.png").status_code == 404              # not signed in
    signed_in(app_client)
    assert f'src="{url}/files/files/fig.png"' in app_client.get(url).text
    assert app_client.get(f"{url}/files/files/fig.png").content == png()


def test_the_session_preview_serves_only_its_guarantor(app_client, tmp_path):
    out, _ = submit_package(app_client, with_figure(tmp_path))
    signed_in(app_client, as_orcid="0000-0002-1825-0097")
    assert app_client.get(f"/submissions/{out['id']}/preview/files/files/fig.png").status_code == 404


def test_a_claimset_alone_has_no_package_files(app_client):
    _, token = submit_json(app_client)
    assert app_client.get(f"/consent/{token}/files/files/fig.png").status_code == 404


def test_a_figure_already_published_is_shown_from_where_it_is(tmp_path):
    """A new version keeps a figure of an earlier one by its address on EntryLib: shown from there."""
    stored = tmp_path / "pub" / "p" / "2026.000009" / "v4" / "files" / "files" / "figures"
    stored.mkdir(parents=True)
    (stored / "a.png").write_bytes(png())
    url = previews.file_url({}, "/consent/t/files/", tmp_path / "pub", "https://entrylib.test")
    a = {"uri": "https://entrylib.test/p/2026.000009/v4/files/files/figures/a.png"}
    assert url(a) == "/p/2026.000009/v4/files/files/figures/a.png"
    assert url({"uri": "files/figures/a.png"}) is None                    # no package: nothing to serve it from
