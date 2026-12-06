"""EPUBCheck errors that remain after tune's first validity pass: <img> in <body>, <hr size/width>, numeric ids,
and the random UUID that mobi.extract writes into an .azw3 unpack."""
import re
import sys
import types
import zipfile

from conftest import build_epub, page, quiet, read
from x3book.tune import hr_attrs_to_css, tune, wrap_block_imgs


def strip_tags(s):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s)).strip()


def test_img_directly_in_body_is_wrapped_in_div():
    src = ('<body class="c"><img src="a.jpg" alt="x"/>\n<p>Text <img src="i.jpg" alt=""/> inline</p>'
           '<img src="b.jpg" alt=""></img><blockquote><img src="q.jpg" alt=""/></blockquote>'
           '<div><img src="d.jpg" alt=""/></div><img src="e.jpg" alt=""/></body>')
    out, n = wrap_block_imgs(src)
    assert n == 4
    assert '<div><img src="a.jpg" alt="x"/></div>' in out
    assert '<div><img src="b.jpg" alt=""></img></div>' in out
    assert '<blockquote><div><img src="q.jpg" alt=""/></div></blockquote>' in out
    assert '<div><img src="e.jpg" alt=""/></div></body>' in out
    # images that already sit in a <p> or <div> are left alone
    assert "<p>Text <img" in out and "<div><div>" not in out and out.count("<div>") == 5  # 4 wrapped + the original one
    assert wrap_block_imgs(out)[1] == 0  # second run changes nothing
    assert strip_tags(out) == strip_tags(src)


def test_img_wrap_ignores_comments_and_void_tags():
    src = '<body><!-- <img src="no.jpg"/> --><p>a<br>b</p><img src="y.jpg" alt=""/></body>'
    out, n = wrap_block_imgs(src)
    assert n == 1 and out.endswith('<div><img src="y.jpg" alt=""/></div></body>') and out.count("<div>") == 1


def test_hr_size_and_width_become_inline_style():
    assert hr_attrs_to_css('<hr class="line" size="1" width="50%"/>') == '<hr class="line" style="height:1px;width:50%"/>'
    assert hr_attrs_to_css('<hr width="80" style="color:red;"/>') == '<hr style="color:red;width:80px"/>'
    assert hr_attrs_to_css('<hr/>') == '<hr/>' and hr_attrs_to_css('<hr class="x" />') == '<hr class="x" />'
    assert hr_attrs_to_css("<hr size='2'>") == '<hr style="height:2px">'


def test_tune_fixes_img_hr_and_numeric_id_together(tmp_path):
    body = ('<h1 id="a">A</h1><img src="images/big.jpg" alt=""/><hr class="line" size="1" width="50%"/>'
            '<h2 id="1DOR-x">Toc</h2><p id="ok">Link <a href="#1DOR-x">here</a> and <a href="c.xhtml#1DOR-x">there</a>'
            ' and <a href="d.xhtml#1DOR-x">other file</a>.</p>')
    ncx_extra = '<navPoint id="n4" playOrder="4"><navLabel><text>Toc</text></navLabel><content src="c.xhtml#1DOR-x"/></navPoint>'
    src = build_epub(tmp_path / "in.epub", chapters={
        "c.xhtml": page("T", body),
        "d.xhtml": page("T", '<h1 id="1DOR-x">Same id, other file</h1><p>Two.</p>')})
    data, _ = read(src)
    with zipfile.ZipFile(src, "w") as z:
        z.writestr("mimetype", data["mimetype"], compress_type=zipfile.ZIP_STORED)
        for n, d in data.items():
            if n == "OEBPS/toc.ncx":
                d = d.replace(b"</navMap>", ncx_extra.encode() + b"</navMap>")
            if n != "mimetype":
                z.writestr(n, d)
    out = str(tmp_path / "out.epub")
    tune(src, out, log=quiet)
    files, _ = read(out)
    c = files["OEBPS/c.xhtml"].decode()
    assert '<h2 id="id-1DOR-x">' in c and 'id="1DOR-x"' not in c
    assert 'href="#id-1DOR-x"' in c and 'href="c.xhtml#id-1DOR-x"' in c
    assert 'href="d.xhtml#id-1DOR-x"' in c  # the same id in another file is renamed there, and the link follows
    assert 'content src="c.xhtml#id-1DOR-x"' in files["OEBPS/toc.ncx"].decode()
    assert 'id="id-1DOR-x"' in files["OEBPS/d.xhtml"].decode()
    assert '<div><img' in c and 'style="height:1px;width:50%"' in c and 'size=' not in c
    assert strip_tags(c) == strip_tags(page("T", body))


def test_valid_ids_are_untouched(tmp_path):
    src = build_epub(tmp_path / "in.epub", chapters={"c.xhtml": page("T", '<h1 id="a-1.b_c">A</h1><p id="_x">t</p>')})
    out = str(tmp_path / "out.epub")
    tune(src, out, log=quiet)
    c = read(out)[0]["OEBPS/c.xhtml"].decode()
    assert 'id="a-1.b_c"' in c and 'id="_x"' in c and "id-" not in c


FONT = b"\x00\x01\x00\x00" + bytes(range(256)) * 8  # longer than the 1024 obfuscated bytes
ENCRYPTION = ('<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container" '
              'xmlns:enc="http://www.w3.org/2001/04/xmlenc#"><enc:EncryptedData>'
              '<enc:EncryptionMethod Algorithm="http://ns.adobe.com/pdf/enc#RC"/><enc:CipherData>'
              '<enc:CipherReference URI="OEBPS/Fonts/f.ttf"/></enc:CipherData></enc:EncryptedData></encryption>')


def adobe_xor(data, uid):
    """Adobe font obfuscation as KindleUnpack writes it: XOR the first 1024 bytes with the 16 UUID bytes."""
    key = bytes.fromhex(re.sub(r"[^0-9a-fA-F]", "", uid.split(":")[-1]))
    return bytes(b ^ key[i % 16] for i, b in enumerate(data[:1024])) + data[1024:]


def fake_mobi(monkeypatch, tmp_path, font=False):
    """mobi.extract stand-in: unpacks to an EPUB whose UUID identifier is new on every call, like the real one;
    with font=True it also holds a font obfuscated with that UUID."""
    calls = []

    def extract(path):
        calls.append(path)
        epub = str(tmp_path / ("unpack%d.epub" % len(calls)))
        build_epub(epub)
        data, _ = read(epub)
        uid = "%032x" % (len(calls) * 7919)
        opf = data["OEBPS/content.opf"].decode().replace(
            "</metadata>", '<dc:identifier opf:scheme="UUID">urn:uuid:%s</dc:identifier></metadata>' % uid)
        with zipfile.ZipFile(epub, "w") as z:
            z.writestr("mimetype", data["mimetype"], compress_type=zipfile.ZIP_STORED)
            for n, d in data.items():
                if n != "mimetype":
                    z.writestr(n, opf.encode() if n == "OEBPS/content.opf" else d)
            if font:
                z.writestr("META-INF/encryption.xml", ENCRYPTION)
                z.writestr("OEBPS/Fonts/f.ttf", adobe_xor(FONT, uid))
        return str(tmp_path), epub

    monkeypatch.setitem(sys.modules, "mobi", types.SimpleNamespace(extract=extract))


def identifier(path):
    opf = read(path)[0]["OEBPS/content.opf"].decode()
    return re.findall(r"<dc:identifier[^>]*>([^<]*)</dc:identifier>", opf)


def test_azw3_uuid_is_pinned_to_the_source_file(tmp_path, monkeypatch):
    fake_mobi(monkeypatch, tmp_path)
    a, b = tmp_path / "a.azw3", tmp_path / "b.azw3"
    a.write_bytes(b"book A")
    b.write_bytes(b"book B")
    outs = []
    for i, src in enumerate((a, a, b)):
        out = str(tmp_path / ("out%d.epub" % i))
        tune(str(src), out, log=quiet)
        outs.append(identifier(out))
    assert outs[0] == outs[1]  # same source, two builds, same identifier
    assert outs[0] != outs[2]  # another book gets another one
    assert outs[0][0] == "urn:test" and re.fullmatch(r"urn:uuid:[0-9a-f-]{36}", outs[0][1])  # only the UUID one is replaced


def test_azw3_font_is_obfuscated_with_the_pinned_uuid(tmp_path, monkeypatch):
    # The font key is the UUID, so a font left with mobi.extract's random key changed every build and no longer
    # decoded with the pinned UUID in the OPF.
    fake_mobi(monkeypatch, tmp_path, font=True)
    src = tmp_path / "a.azw3"
    src.write_bytes(b"book A")
    fonts = []
    for i in range(2):
        out = str(tmp_path / ("out%d.epub" % i))
        tune(str(src), out, log=quiet)
        fonts.append(read(out)[0]["OEBPS/Fonts/f.ttf"])
        assert adobe_xor(fonts[-1], identifier(out)[-1]) == FONT
    assert fonts[0] == fonts[1]


def test_rebuild_at_another_time_gives_the_same_bytes(tmp_path, monkeypatch):
    import time
    src = build_epub(tmp_path / "in.epub")
    outs = []
    for i, t in enumerate((1.7e9, 1.8e9)):  # zip entry times would differ between these two builds
        monkeypatch.setattr(time, "time", lambda t=t: t)
        out = tmp_path / ("out%d.epub" % i)
        tune(src, str(out), log=quiet)
        outs.append(out.read_bytes())
    assert outs[0] == outs[1]
