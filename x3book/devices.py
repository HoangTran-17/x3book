"""Keep books on e-reader storage in sync with a source folder, and read CrossVi reading progress.

`diff` compares a device folder with the wanted set from a manifest (dry-run unless --apply).
`progress` reads /.crosspoint/epub_<hash>/progress.bin from an X3 SD card (report only).
"""
import hashlib
import json
import re
import shutil
import struct
import zipfile
from fnmatch import fnmatch
from pathlib import Path

TAG_RE = re.compile(r"\s*\[(?:Flashbook X3|Flashbook|X3)\]", re.I)
# Entries that differ only by UUID / TOC id when a book is rebuilt; the reader treats a changed UUID as a new book.
UUID_ONLY = {"OEBPS/content.opf", "OEBPS/toc.ncx"}


def key(name):
    return TAG_RE.sub("", Path(name).stem).lower()


def md5(p):
    h = hashlib.md5()
    with open(p, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


def fat_suspect(name):
    # FAT corruption shows up as control characters or U+FFFD in names (seen on the X3 card before).
    return any(ord(c) < 32 or c == "�" for c in name)


def uuid_only_diff(a, b):
    try:
        za, zb = zipfile.ZipFile(a), zipfile.ZipFile(b)
        da = {i.filename: hashlib.md5(za.read(i)).digest() for i in za.infolist()}
        db = {i.filename: hashlib.md5(zb.read(i)).digest() for i in zb.infolist()}
    except (zipfile.BadZipFile, OSError):
        return False
    return da.keys() == db.keys() and {n for n in da if da[n] != db[n]} <= UUID_ONLY


def wanted(manifest, dev):
    src = Path(manifest["src_root"])
    out = {}
    for s in dev["sets"]:
        for p in sorted((src / s["source"]).glob("*")):
            if p.is_file() and fnmatch(p.name, s["glob"]):
                out[p.name] = p
    return out


def plan(manifest, name, mount=None):
    dev = manifest["devices"][name]
    root = Path(mount or dev["mount"])
    folder = root / dev["dir"]
    want = wanted(manifest, dev)
    have = {p.name: p for p in folder.glob("*") if p.is_file()} if folder.is_dir() else {}
    bad = [n for n in have if fat_suspect(n)]
    if bad:
        raise SystemExit(f"STOP: suspicious names on {folder} ({len(bad)}); back up + chkdsk before writing")
    keep = set(dev.get("keep", []))
    want_keys = {key(n): n for n in want}
    acts = []
    for n, src in want.items():
        if n not in have:
            acts.append(("copy", n, src, None))
        elif md5(src) != md5(have[n]):
            if uuid_only_diff(src, have[n]):
                acts.append(("skip-uuid", n, src, have[n]))
            else:
                acts.append(("replace", n, src, have[n]))
    for n, p in have.items():
        if n in want or n in keep:
            continue
        # same book, older name/version -> stale (new replaces old); anything else is not ours
        if key(n) in want_keys:
            acts.append(("delete-old", n, None, p))
        elif any(fnmatch(n, s["glob"]) for s in dev["sets"]):
            acts.append(("extra", n, None, p))
    return folder, acts


def apply(folder, acts, backup):
    backup = Path(backup)
    backup.mkdir(parents=True, exist_ok=True)
    for kind, n, src, dst in acts:
        if kind in ("replace", "delete-old"):
            shutil.copy2(dst, backup / n)
        if kind in ("copy", "replace"):
            shutil.copy2(src, folder / n)
            if md5(src) != md5(folder / n):
                raise SystemExit(f"md5 mismatch after copy: {n}")
        elif kind == "delete-old":
            dst.unlink()


def hash32(b):
    # libstdc++ std::hash<std::string> on 32-bit ESP32 (_Hash_bytes, seed 0xc70f6907); matches Epub.cpp:401.
    M, m = 0xFFFFFFFF, 0x5BD1E995
    h, i = (0xC70F6907 ^ len(b)) & M, 0
    while len(b) - i >= 4:
        k = int.from_bytes(b[i:i + 4], "little")
        k = k * m & M
        k ^= k >> 24
        k = k * m & M
        h = (h * m & M) ^ k
        i += 4
    r = len(b) - i
    if r == 3:
        h ^= b[i + 2] << 16
    if r >= 2:
        h ^= b[i + 1] << 8
    if r >= 1:
        h ^= b[i]
        h = h * m & M
    h ^= h >> 13
    h = h * m & M
    return h ^ (h >> 15)


def spine_count(epub):
    z = zipfile.ZipFile(epub)
    opf = next(n for n in z.namelist() if n.endswith(".opf"))
    return len(re.findall(r"<itemref\b", z.read(opf).decode("utf8", "replace")))


def progress(mount, dirs=("Books", "")):
    mount = Path(mount)
    rows = []
    for d in dirs:
        for p in sorted((mount / d).glob("*.epub")):
            path = "/" + (f"{d}/" if d else "") + p.name
            pf = mount / ".crosspoint" / f"epub_{hash32(path.encode('utf8'))}" / "progress.bin"
            if not pf.exists():
                rows.append((p.name, None))
                continue
            b = pf.read_bytes()
            sp, pg = struct.unpack("<HH", b[:4])
            pc = struct.unpack("<H", b[4:6])[0] if len(b) >= 6 else 0
            n = spine_count(p)
            done = sp >= n - 1 and (pc == 0 or pg >= pc - 1)
            rows.append((p.name, {"spine": sp, "of": n, "page": pg, "pages": pc, "done": done}))
    return rows


def run(a):
    manifest = json.loads(Path(a.manifest).read_text(encoding="utf8"))
    if a.dev_cmd == "progress":
        for name, r in progress(a.mount or manifest["devices"]["x3"]["mount"]):
            print(f"{name}: " + ("chưa mở" if r is None else
                  f"chương {r['spine']}/{r['of'] - 1}, trang {r['page'] + 1}/{r['pages'] or '?'}" + (" — ĐỌC XONG" if r["done"] else "")))
        return 0
    folder, acts = plan(manifest, a.device, a.mount)
    todo = [x for x in acts if x[0] != "skip-uuid"]
    for kind, n, _, _ in acts[:15]:
        print(f"{kind:11} {n}")
    if len(acts) > 15:
        print(f"... +{len(acts) - 15} more")
    print(f"{len(todo)} change(s), {len(acts) - len(todo)} skipped (UUID-only)")
    if a.apply and todo:
        apply(folder, todo, a.backup)
        print("applied; backup of replaced/removed files in", a.backup)
    return 0
