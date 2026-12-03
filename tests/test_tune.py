import io
import re
import zipfile

import pytest
from PIL import Image

from conftest import build_epub, page, quiet, read
from x3book.check import check
from x3book.epaper import Extras
from x3book.tune import tune


def ncx_labels(data):
    return re.findall(r"<text>([^<]*)</text>", data["OEBPS/toc.ncx"].decode())[1:]


def test_images_and_zip_layout(epub, tmp_path):
    out = str(tmp_path / "out.epub")
    tune(epub, out, log=quiet)
    data, _ = read(out)
    im = Image.open(io.BytesIO(data["OEBPS/images/big.jpg"]))
    assert max(im.size) == 792
    assert im.mode == "L"
    assert not im.info.get("progressive") and not im.info.get("progression")
    with zipfile.ZipFile(out) as z:
        first = z.infolist()[0]
    assert first.filename == "mimetype" and first.compress_type == zipfile.ZIP_STORED


def test_entities_become_numeric(epub, tmp_path):
    out = str(tmp_path / "out.epub")
    tune(epub, out, log=quiet)
    data, _ = read(out)
    assert b"&emsp;" not in data["OEBPS/ch1.xhtml"]
    assert b"&#8195;" in data["OEBPS/ch1.xhtml"]


def test_only_text_free_tables_are_unwrapped(tmp_path):
    body = ('<h1 id="a">A</h1><table><tr><td><img src="images/big.jpg"/></td></tr></table>'
            '<table><tr><td>real data</td></tr></table>')
    src = build_epub(tmp_path / "t.epub", chapters={"c.xhtml": page("T", body)})
    out = str(tmp_path / "out.epub")
    tune(src, out, log=quiet)
    data, _ = read(out)
    assert data["OEBPS/c.xhtml"].count(b"<table") == 1
    assert b"real data" in data["OEBPS/c.xhtml"]


def test_relabel_and_drop(epub, tmp_path):
    out = str(tmp_path / "out.epub")
    tune(epub, out, {"relabel": {"ALPHA": "Alpha"}, "drop": ["Delta"]}, log=quiet)
    data, _ = read(out)
    assert ncx_labels(data) == ["Alpha", "Beta"]


def test_split_gives_each_chapter_its_own_file(epub, tmp_path):
    out = str(tmp_path / "out.epub")
    plan = {"split": [{"file": "ch1.xhtml", "before_id": "b"}, {"file": "ch1.xhtml", "before_text": "GAMMA"}],
            "relabel": {"Beta": "Beta (tuned)"}}
    tune(epub, out, plan, log=quiet)
    data, names = read(out)
    assert len([n for n in names if n.startswith("OEBPS/ch1")]) == 3
    toc = data["OEBPS/toc.ncx"].decode()
    srcs = re.findall(r'<content src="([^"]+)"', toc)
    assert len({s.split("#")[0] for s in srcs}) == 3  # one file per TOC entry
    assert "Beta (tuned)" in toc
    assert check(out, log=quiet) == []


def test_missing_label_is_an_error(epub, tmp_path):
    with pytest.raises(SystemExit):
        tune(epub, str(tmp_path / "o.epub"), {"relabel": {"Nope": "x"}}, log=quiet)


def test_chapters_from_heading_paragraphs(tmp_path):
    body = ('<p class="ch">1</p><p class="ch">FIRST ONE</p><p>text</p>'
            '<p class="ch">SECOND</p><p>more</p>')
    src = build_epub(tmp_path / "c.epub", chapters={"only.xhtml": page("T", body)})
    out = str(tmp_path / "o.epub")
    tune(src, out, {"chapters_from": {"class": "ch"}}, log=quiet)
    data, _ = read(out)
    assert ncx_labels(data) == ["1. First one", "Second"]
    assert check(out, log=quiet) == []


def tuned(tmp_path, body, plan, **kw):
    """Tune a one-page book and return its files."""
    src = build_epub(tmp_path / "in.epub", chapters={"c.xhtml": page("T", '<h1 id="a">A</h1>' + body)}, **kw)
    out = str(tmp_path / "out.epub")
    tune(src, out, plan, log=quiet)
    data, _ = read(out)
    return data


def test_plan_tables_list(tmp_path):
    body = ('<table><tr><th></th><th>Size</th><th>Note</th></tr>'
            '<tr><td>Small</td><td>10</td><td>Fits.</td></tr><tr><td>Big</td><td>20</td><td></td></tr></table>'
            '<table><tr><td>one</td><td>two</td></tr></table>'
            '<table><tr><td colspan="2">merged</td></tr></table>'
            '<table><tr><td><img src="images/big.jpg" alt=""/></td></tr></table>')
    html = tuned(tmp_path, body, {"tables": "list"})["OEBPS/c.xhtml"].decode()
    assert "<p><strong>Small</strong>: Size: 10; Note: Fits.</p>\n<p><strong>Big</strong>: Size: 20</p>" in html
    assert "<p>one; two</p>" in html
    assert html.count("<table") == 1 and 'colspan="2"' in html  # spans cannot be flattened safely
    assert '<div><img src="images/big.jpg" alt=""/></div>' in html


def test_plan_tables_other_value_keeps_tables(tmp_path):
    html = tuned(tmp_path, "<table><tr><td>one</td></tr></table>", {"tables": "keep"})["OEBPS/c.xhtml"]
    assert b"<table><tr><td>one</td></tr></table>" in html


def test_plan_cjk_sources(tmp_path):
    body = ('<p>中文 outside stays</p><div class="sources">'
            '<p>Smith, Some Long Latin Title Here 2020; <a href="https://example.com/a;b">link</a></p>'
            '<p>张三 等 (某某期刊) Effects of Sample Data on Tests, 2021</p>'
            '<p>王五：《书名》 <a href="https://example.com/x">原文</a>; 李四 2019</p>'
            '<p>纯中文</p></div>')
    html = tuned(tmp_path, body, {"cjk_sources": True})["OEBPS/c.xhtml"].decode()
    assert "<p>中文 outside stays</p>" in html
    assert '<p>Smith, Some Long Latin Title Here 2020; <a href="https://example.com/a;b">link</a></p>' in html
    assert "et al." not in html  # the Chinese "et al." is only rewritten after a Latin name
    assert "<p>Effects of Sample Data on Tests, 2021</p>" in html
    assert '<p>[tiếng Trung] <a href="https://example.com/x">原文</a></p>' in html
    assert "<p>[nguồn tiếng Trung, xem bản gốc]</p>" in html
    assert not re.search("[张某王书李纯]", html)


def test_plan_cjk_sources_et_al(tmp_path):
    body = '<div class="sources"><p>Smith 等, Sample Title About Nothing 2020</p></div>'
    html = tuned(tmp_path, body, {"cjk_sources": True})["OEBPS/c.xhtml"].decode()
    assert "<p>Smith et al., Sample Title About Nothing 2020</p>" in html


def test_plan_char_map_edits_text_nodes_only(tmp_path):
    body = '<p title="20℃">20℃ and 10⁻¹ ≥ 5</p>'
    plan = {"char_map": {"℃": "°C", "⁻": "^-", "⁻¹": "^-1", "≥": "&gt;=", "Beta": "B"}}
    data = tuned(tmp_path, body, plan)
    assert '<p title="20℃">20°C and 10^-1 &gt;= 5</p>' in data["OEBPS/c.xhtml"].decode()  # longest key wins
    assert "<text>B</text>" in data["OEBPS/toc.ncx"].decode()


def test_plan_replace_text(tmp_path):
    rules = [{"file": "c.xhtml", "old": "<p>old</p>", "new": "<p>new ℃</p>"}, {"old": "every", "new": "each"}]
    html = tuned(tmp_path, "<p>old</p><p>every file</p>", {"replace_text": rules, "char_map": {"℃": "°C"}})["OEBPS/c.xhtml"]
    assert "<p>new °C</p><p>each file</p>" in html.decode()  # replace_text runs before char_map


@pytest.mark.parametrize("rule", [{"old": "not there", "new": "x"}, {"file": "other.xhtml", "old": "old", "new": "x"}])
def test_plan_replace_text_without_match_is_an_error(tmp_path, rule):
    with pytest.raises(SystemExit, match="replace_text"):
        tuned(tmp_path, "<p>old</p>", {"replace_text": [rule]})


def test_plan_strip_fonts(tmp_path):
    kw = dict(css=b"@font-face { src: url(fonts/a.ttf) }\np { margin: 0; }\n", extra_files={"OEBPS/fonts/a.ttf": b"x"},
              extra_manifest='<item id="f1" href="fonts/a.ttf" media-type="font/ttf"/>')
    extras = Extras()
    src = build_epub(tmp_path / "in.epub", **kw)
    tune(src, str(tmp_path / "out.epub"), {"strip_fonts": True}, extras, log=quiet)
    data, names = read(tmp_path / "out.epub")
    assert "OEBPS/fonts/a.ttf" not in names and b"a.ttf" not in data["OEBPS/content.opf"]
    assert data["OEBPS/style.css"] == b"p { margin: 0; }\n"
    assert extras == Extras()  # the caller's options are not changed


def test_unknown_plan_key_warns_on_stderr(epub, tmp_path, capsys):
    tune(epub, str(tmp_path / "o.epub"), {"relable": {}, "strip_fonts": False}, log=quiet)
    err = capsys.readouterr().err
    assert "relable" in err and "strip_fonts" not in err


def test_known_plan_keys_do_not_warn(epub, tmp_path, capsys):
    tune(epub, str(tmp_path / "o.epub"), {"drop": ["Delta"], "tables": "list"}, log=quiet)
    assert capsys.readouterr().err == ""


# ---- EPUBCheck errors that exist in the source book and need no change to the reading text ----
def with_opf(src, edit):
    """Rewrite the OPF of a test book (build_epub always writes a 2.0 package)."""
    data, _ = read(src)
    data["OEBPS/content.opf"] = edit(data["OEBPS/content.opf"].decode()).encode()
    with zipfile.ZipFile(src, "w") as z:
        z.writestr("mimetype", data["mimetype"], compress_type=zipfile.ZIP_STORED)
        for n, d in data.items():
            if n != "mimetype":
                z.writestr(n, d)
    return src


def test_empty_title_gets_the_book_title(tmp_path):
    html = tuned(tmp_path, "<p>Body &amp; text.</p>", {})["OEBPS/c.xhtml"].decode()
    assert "<title>T</title>" in html  # a filled title is left alone
    src = build_epub(tmp_path / "e.epub", chapters={"c.xhtml": page("", '<h1 id="a">A</h1><p>Body.</p>').replace(
        "<title></title>", "<title/>"), "d.xhtml": page("", "<p>Two.</p>")})
    out = str(tmp_path / "o.epub")
    tune(src, out, log=quiet)
    data, _ = read(out)
    for name in ("OEBPS/c.xhtml", "OEBPS/d.xhtml"):
        assert "<title>Test</title>" in data[name].decode()  # dc:title of the OPF
    assert b"<p>Body.</p>" in data["OEBPS/c.xhtml"] and b"<p>Two.</p>" in data["OEBPS/d.xhtml"]


def test_img_without_alt_gets_empty_alt(tmp_path):
    body = ('<p><img src="images/big.jpg"/></p><p><img class="x" src="images/big.jpg" alt="Photo &gt; 1"></img></p>'
            '<p><img src="images/big.jpg" ALT=""/></p><p><img alt="Image" src="images/big.jpg" /></p>')
    html = tuned(tmp_path, body, {})["OEBPS/c.xhtml"].decode()
    assert '<img src="images/big.jpg" alt=""/>' in html
    assert 'alt="Photo &gt; 1"' in html and html.count('alt=""') == 1 and 'ALT=""' in html and 'alt="Image"' in html
    assert html.count("<img") == 4


def test_epub2_html5_doctype_is_dropped_but_epub3_keeps_it(tmp_path):
    page_html = page("T", '<h1 id="a">A</h1>').replace("<html", "<!DOCTYPE html>\n<html", 1)
    src = build_epub(tmp_path / "in.epub", chapters={"c.xhtml": page_html})
    out = str(tmp_path / "out.epub")
    tune(src, out, log=quiet)
    assert b"<!DOCTYPE" not in read(out)[0]["OEBPS/c.xhtml"]
    v3 = with_opf(build_epub(tmp_path / "v3.epub", chapters={"c.xhtml": page_html}),
                  lambda o: o.replace('version="2.0"', 'version="3.0"'))
    tune(v3, out, log=quiet)
    assert b"<!DOCTYPE html>" in read(out)[0]["OEBPS/c.xhtml"]


def test_invalid_opf_date_and_empty_tours_are_dropped(tmp_path):
    def edit(opf):
        opf = opf.replace("</metadata>", '<dc:date opf:event="publication">0101-01-01 00:00:00+00:00</dc:date></metadata>')
        return opf.replace("</package>", "<tours>\n</tours></package>")
    src = with_opf(build_epub(tmp_path / "in.epub"), edit)
    out = str(tmp_path / "out.epub")
    tune(src, out, log=quiet)
    opf = read(out)[0]["OEBPS/content.opf"].decode()
    assert "<dc:date" not in opf and "<tours" not in opf
    good = with_opf(build_epub(tmp_path / "g.epub"), lambda o: o.replace(
        "</metadata>", "<dc:date>2020-08-10T17:00:00+00:00</dc:date><dc:date>1999</dc:date></metadata>"))
    tune(good, out, log=quiet)
    opf = read(out)[0]["OEBPS/content.opf"].decode()
    assert opf.count("<dc:date>") == 2  # valid W3CDTF dates stay
