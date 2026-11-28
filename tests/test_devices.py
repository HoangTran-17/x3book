import json
import zipfile

import pytest

from x3book import devices


def mk_epub(p, uuid="a", body="x"):
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("OEBPS/content.opf", f"<opf>{uuid}<itemref idref='a'/><itemref idref='b'/></opf>")
        z.writestr("OEBPS/toc.ncx", uuid)
        z.writestr("OEBPS/t.xhtml", body)


def setup(tmp_path):
    src = tmp_path / "src" / "X3"
    src.mkdir(parents=True)
    dev = tmp_path / "dev" / "Books"
    dev.mkdir(parents=True)
    m = {"src_root": str(tmp_path / "src"), "devices": {"x3": {"mount": str(tmp_path / "dev"), "dir": "Books",
         "sets": [{"source": "X3", "glob": "*[[]Flashbook X3[]].epub"}], "keep": ["mine.epub"]}}}
    return src, dev, m


def test_diff_actions(tmp_path):
    src, dev, m = setup(tmp_path)
    mk_epub(src / "A [Flashbook X3].epub")
    mk_epub(src / "B [Flashbook X3].epub", body="new")
    mk_epub(src / "C [Flashbook X3].epub", uuid="new")
    mk_epub(dev / "B [Flashbook X3].epub", body="old")
    mk_epub(dev / "C [Flashbook X3].epub", uuid="old")
    mk_epub(dev / "A [Flashbook X3] (ban 1).epub")
    mk_epub(dev / "mine.epub")
    mk_epub(dev / "Other [Flashbook X3].epub")
    _, acts = devices.plan(m, "x3")
    got = {(k, n) for k, n, *_ in acts}
    assert ("copy", "A [Flashbook X3].epub") in got
    assert ("replace", "B [Flashbook X3].epub") in got
    assert ("skip-uuid", "C [Flashbook X3].epub") in got
    assert ("extra", "Other [Flashbook X3].epub") in got
    assert not any(n == "mine.epub" for _, n in got)


def test_apply_backs_up_and_verifies(tmp_path):
    src, dev, m = setup(tmp_path)
    mk_epub(src / "B [Flashbook X3].epub", body="new")
    mk_epub(dev / "B [Flashbook X3].epub", body="old")
    folder, acts = devices.plan(m, "x3")
    devices.apply(folder, acts, tmp_path / "bk")
    assert devices.md5(folder / "B [Flashbook X3].epub") == devices.md5(src / "B [Flashbook X3].epub")
    assert (tmp_path / "bk" / "B [Flashbook X3].epub").exists()


def test_garbage_name_stops(tmp_path):
    _, dev, m = setup(tmp_path)
    (dev / "ab\ufffdc.epub").write_bytes(b"x")
    with pytest.raises(SystemExit):
        devices.plan(m, "x3")


def test_hash_matches_real_card():
    # verified against directories on a real X3 card (28/11/2026)
    assert devices.hash32("/Books/Plato tong quan - Bien soan ve Plato [Flashbook X3].epub".encode()) == 308035137
    assert devices.hash32("/How to Do Great Work.epub".encode()) == 1154078591


def test_progress(tmp_path):
    mount = tmp_path
    (mount / "Books").mkdir()
    p = mount / "Books" / "a.epub"
    mk_epub(p)
    d = mount / ".crosspoint" / f"epub_{devices.hash32(b'/Books/a.epub')}"
    d.mkdir(parents=True)
    (d / "progress.bin").write_bytes(bytes([1, 0, 4, 0, 5, 0, 0, 0, 0, 0]))
    rows = devices.progress(mount)
    assert rows[0][1]["spine"] == 1 and rows[0][1]["done"] is True  # 2 spine items, last item, last page
