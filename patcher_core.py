# -*- coding: utf-8 -*-
"""
Core patch logic for the theHunter:COTW Thai mod installer.
In-place patch of the StringLookup archive (Thai strings) + the UI archive (Thai font + logo).
Small backup (~1MB) enables clean uninstall (no need to keep 900MB arcs).
Entries are found by their name hash in every game*.tab: game updates repack the archives
(Dec 2026: StringLookup game72 #495 -> game75 #517, font/logo game78 #3697/#3722 -> game82 #88/#113).
"""
import struct, json, os
from pathlib import Path

SP = 448
ALIGN = 0x1000
STR_HASH = 0xB8D20A3C   # StringLookup ADF
FONT_HASH = 0x29A97C26  # font_en.gfx (CFX)
LOGO_HASH = 0xAF241549  # UI atlas holding the main-menu logo
# Thai non-spacing marks that vanish if they are the LAST char (Scaleform bug)
TRAILMARK = set([0x0E31]) | set(range(0x0E34, 0x0E3B)) | set(range(0x0E47, 0x0E4F))


def _rd(pool, off, n=2000):   # MUST match the n used to build thai_full.json keys
    if off < 0 or off >= len(pool):
        return None
    e = pool.find(b'\x00', off, off + n)
    e = e if e != -1 else min(off + n, len(pool))
    try:
        return pool[off:e].decode('utf-8', 'strict')
    except Exception:
        return None


def _tab_entry(tab, idx):
    o = 0xC + idx * 12
    return struct.unpack_from("<III", tab, o)  # (hash, offset, size)


def _tab_set(tab, idx, offset, size):
    o = 0xC + idx * 12
    struct.pack_into("<I", tab, o + 4, offset)
    struct.pack_into("<I", tab, o + 8, size)


def build_string_entry(entry, trans, keyov, hk):
    """Grow the StringLookup pool with Thai. Returns (new_entry_bytes, blen)."""
    entry = bytearray(entry)
    assert struct.unpack_from("<I", entry, 0)[0] == 0x41444620, "not an ADF entry"
    poolrel = struct.unpack_from("<I", entry, 96 + 0x10)[0]   # 14,130,912 in v0.14; grows when the game adds strings
    assert SP - 96 < poolrel < len(entry), "unexpected pool layout (game version mismatch?)"
    pool_base = 96 + poolrel
    pool = bytes(entry[pool_base:])
    pool_used = struct.unpack_from("<I", entry, 96 + 0x18)[0]
    inst_off = struct.unpack_from("<I", entry, 0x0C)[0]
    total = struct.unpack_from("<I", entry, 0x28)[0]
    assert total == len(entry), "entry size mismatch"
    insert_pos = pool_base + pool_used
    assert insert_pos <= inst_off, "insert past metadata"
    # (hash, offset) table: offset + count come from the instance header, never hard-coded —
    # the bytes right after the table belong to another array (v1.2 pre-fix wrote into it)
    assert struct.unpack_from("<I", entry, 96 + 0x20)[0] == SP - 96, "unexpected table layout (game version mismatch?)"
    nslots = struct.unpack_from("<I", entry, 96 + 0x28)[0]   # 22079 in game v0.14

    blob = bytearray(); newoffs = {}
    for i in range(nslots):
        h = struct.unpack_from("<I", entry, SP + i * 8)[0]
        t = struct.unpack_from("<I", entry, SP + i * 8 + 4)[0]
        en = _rd(pool, t) if 0 < t < len(pool) else None
        kn = hk.get("%08X" % h)
        th = None
        if kn and kn in keyov:
            th = keyov[kn]
        elif en:
            th = trans.get(en)
        if th and ord(th[-1]) in TRAILMARK:
            th = th + " "
        if th:
            newoffs[i] = pool_used + len(blob)
            blob.extend(th.encode('utf-8') + b'\x00')
    blen = len(blob)

    new = bytearray(entry[:insert_pos]) + blob + bytearray(entry[insert_pos:])

    def add(off, delta):
        v = struct.unpack_from("<I", new, off)[0]
        struct.pack_into("<I", new, off, v + delta)
    add(96 + 0x18, blen)  # pool_used
    add(0x0C, blen)       # instance_offset
    add(0x14, blen)       # typedef_offset
    add(0x1C, blen)       # stringhash_offset
    add(0x24, blen)       # nametable_offset
    add(0x28, blen)       # total_size
    new_inst_off = struct.unpack_from("<I", new, 0x0C)[0]
    add(new_inst_off + 12, blen)  # instance[0].size
    for i, no in newoffs.items():
        struct.pack_into("<I", new, SP + i * 8 + 4, no)
    return bytes(new), blen


def layout(game_root):
    """Where the StringLookup, the font and the logo atlas live now: {"str"|"font"|"logo": (arc, tab, index)},
    found by name hash in every game*.tab. Raises FileNotFoundError if one is missing."""
    a = Path(game_root) / "archives_win64"
    want = {STR_HASH: "str", FONT_HASH: "font", LOGO_HASH: "logo"}
    found = {}
    for t in sorted(a.glob("game*.tab")):
        tab = t.read_bytes()
        for i in range((len(tab) - 0xC) // 12):
            k = want.get(struct.unpack_from("<I", tab, 0xC + i * 12)[0])
            if k:
                found[k] = (t.with_suffix(".arc"), t, i)
    missing = [k for k in want.values() if k not in found]
    if missing:
        raise FileNotFoundError("game entries not found: " + ", ".join(missing))
    if found["font"][1] != found["logo"][1]:
        raise FileNotFoundError("font and logo are in different archives (unsupported game version)")
    return found


def find_game():
    """Best-effort auto-detect of the COTW install (Epic/Steam). Returns path or ''."""
    import re
    cands = []
    pf = [os.environ.get("ProgramFiles", r"C:\Program Files"),
          os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")]
    for p in pf:
        cands.append(Path(p) / "Epic Games" / "theHunterCallOfTheWild")
        cands.append(Path(p) / "Steam" / "steamapps" / "common" / "theHunterCotW")
        vdf = Path(p) / "Steam" / "steamapps" / "libraryfolders.vdf"
        if vdf.exists():
            try:
                for m in re.findall(r'"path"\s*"([^"]+)"', vdf.read_text(errors='ignore')):
                    cands.append(Path(m.replace('\\\\', '\\')) / "steamapps" / "common" / "theHunterCotW")
            except Exception:
                pass
    for d in "CDEFGH":
        cands.append(Path(f"{d}:/Epic/theHunterCallOfTheWild"))
        cands.append(Path(f"{d}:/Program Files/Epic Games/theHunterCallOfTheWild"))
        cands.append(Path(f"{d}:/SteamLibrary/steamapps/common/theHunterCotW"))
        cands.append(Path(f"{d}:/Games/theHunterCallOfTheWild"))
    for c in cands:
        try:
            if (c / "theHunterCotW_F.exe").exists() and (c / "archives_win64").is_dir():
                return str(c)
        except Exception:
            pass
    return ""


def _backup_matches(game_root):
    """True only if the game files are still the modded ones this backup was made for.
    After a game update or Verify Files the backup is stale: restoring it would truncate the new archives."""
    try:
        m = json.loads((Path(game_root) / "archives_win64" / "_thaimod_backup" / "manifest.json").read_text())
        L = layout(game_root)
        sa, st, si = L["str"]
        ga, gt, fi = L["font"]
        if m.get("str_arc") != sa.stem or m.get("gfx_arc") != ga.stem:   # pre-1.3 backup or the game repacked
            return False
        _, so, ss = _tab_entry(st.read_bytes(), si)
        _, fo, fs = _tab_entry(gt.read_bytes(), fi)
        return (so == (m["clean_str"] + ALIGN - 1) // ALIGN * ALIGN and sa.stat().st_size == so + ss
                and fo == (m["clean_gfx"] + ALIGN - 1) // ALIGN * ALIGN and ga.stat().st_size == fo + fs)
    except Exception:
        return False


def validate(game_root, moddata):
    """Return dict: valid, message, version_ok, already_installed."""
    root = Path(game_root)
    if not (root / "theHunterCotW_F.exe").exists():
        return {"valid": False, "message": "ไม่พบ theHunterCotW_F.exe — เลือกโฟลเดอร์หลักของเกม"}
    try:
        L = layout(root)
    except FileNotFoundError:
        return {"valid": False, "message": "หาไฟล์ข้อความ/ฟอนต์ของเกมไม่เจอ — โฟลเดอร์นี้ไม่ใช่เกม COTW หรือเกมเวอร์ชันนี้ยังไม่รองรับ"}
    ref = json.loads((Path(moddata) / "refinfo.json").read_text(encoding='utf-8'))
    already = _backup_matches(root)   # a stale backup (game updated since) does not count
    sa = L["str"][0]
    sz = sa.stat().st_size
    version_ok = (sa.stem == ref["str_arc"] and sz == ref["str_arc_size"]) or already
    msg = "พบเกม COTW ✓"
    if already:
        msg += "  (ติดตั้งมอดไว้แล้ว — กด INSTALL เพื่ออัปเดต)"
    elif not version_ok:
        msg += f"  ⚠️ เวอร์ชันอาจไม่ตรง (คาด {ref['str_arc']} {ref['str_arc_size']:,} ไบต์, พบ {sa.stem} {sz:,}) — ติดตั้งได้แต่เสี่ยง"
    return {"valid": True, "message": msg, "version_ok": version_ok, "already_installed": already}


def _load_mod(moddata):
    md = Path(moddata)
    trans = json.loads((md / "thai_full.json").read_text(encoding='utf-8'))
    if "translations" in trans:
        trans = trans["translations"]
    ov = json.loads((md / "overrides_th.json").read_text(encoding='utf-8')).get("overrides", {})
    trans = dict(trans); trans.update(ov)
    keyov = json.loads((md / "overrides_by_key.json").read_text(encoding='utf-8')).get("overrides", {})
    hk = json.loads((md / "hash_keyname.json").read_text(encoding='utf-8'))
    return trans, keyov, hk


def install(game_root, moddata, progress=lambda p, m: None):
    root = Path(game_root)
    bkdir = root / "archives_win64" / "_thaimod_backup"
    # 1) if already installed, restore first so we build from the clean base
    #    BUT: if backup manifest is stale (game updated after mod was installed),
    #    the stored clean sizes are wrong and calling uninstall would DAMAGE the new archives.
    if (bkdir / "manifest.json").exists():
        if not _backup_matches(root):
            progress(2, "ตรวจพบเกม update ใหม่ · ลบ backup เก่า (ไม่ถอนการติดตั้ง)...")
            for p in bkdir.glob("*"):
                try: p.unlink()
                except Exception: pass
            try: bkdir.rmdir()
            except Exception: pass
        else:
            progress(2, "คืนค่าเดิมก่อนติดตั้งใหม่...")
            uninstall(game_root, quiet=True)
    bkdir.mkdir(parents=True, exist_ok=True)

    progress(5, "สำรองไฟล์เดิม (backup)...")
    L = layout(root)
    sa, st, si = L["str"]               # archive with the StringLookup (game72 in v0.14, game75 since Dec 2026)
    ga, gt, fi = L["font"]              # archive with the font + logo atlas (game78 -> game82)
    li = L["logo"][2]
    clean_str = sa.stat().st_size
    clean_gfx = ga.stat().st_size
    (bkdir / "str.tab.bak").write_bytes(st.read_bytes())
    (bkdir / "gfx.tab.bak").write_bytes(gt.read_bytes())
    # original logo entry bytes (for restore)
    _, lo, ls = _tab_entry(gt.read_bytes(), li)
    with open(ga, "rb") as f:
        f.seek(lo); (bkdir / "logo_orig.bin").write_bytes(f.read(ls))
    (bkdir / "manifest.json").write_text(json.dumps(
        {"str_arc": sa.stem, "gfx_arc": ga.stem, "clean_str": clean_str, "clean_gfx": clean_gfx,
         "logo_off": lo, "logo_size": ls}))

    # 2) patch the strings
    progress(15, "โหลดข้อมูลคำแปล...")
    trans, keyov, hk = _load_mod(moddata)
    tab_s = bytearray(st.read_bytes())
    _, ro, size = _tab_entry(tab_s, si)
    with open(sa, "rb") as f:
        f.seek(ro); entry = f.read(size)
    progress(30, "สร้างข้อความไทย (2 หมื่นคำ)...")
    new_entry, blen = build_string_entry(entry, trans, keyov, hk)
    new_off = (clean_str + ALIGN - 1) // ALIGN * ALIGN
    progress(55, f"เขียนไฟล์ {sa.stem} (ข้อความ)...")
    with open(sa, "r+b") as f:
        f.truncate(clean_str)               # ensure clean base
        f.seek(clean_str); f.write(b'\x00' * (new_off - clean_str))
        f.write(new_entry)
    _tab_set(tab_s, si, new_off, len(new_entry))
    st.write_bytes(tab_s)

    # 3) patch font + logo
    progress(75, "ติดตั้งฟอนต์ไทย + โลโก้...")
    tab_g = bytearray(gt.read_bytes())
    # logo: in-place overwrite (same size)
    logo = (Path(moddata) / "logo_2562.bin").read_bytes()
    _, lo2, ls2 = _tab_entry(tab_g, li)
    assert len(logo) == ls2, "logo size mismatch (game version?)"
    # font: append + retarget
    font = (Path(moddata) / "font_en.gfx").read_bytes()
    assert font[:3] == b'CFX', "font not CFX"
    font_off = (clean_gfx + ALIGN - 1) // ALIGN * ALIGN
    with open(ga, "r+b") as f:
        f.truncate(clean_gfx)
        f.seek(lo2); f.write(logo)                       # logo overwrite
        f.seek(clean_gfx); f.write(b'\x00' * (font_off - clean_gfx))
        f.write(font)                                    # font append
    _tab_set(tab_g, fi, font_off, len(font))
    gt.write_bytes(tab_g)
    progress(100, "ติดตั้งเสร็จสมบูรณ์! 🇹🇭")
    return True


def uninstall(game_root, quiet=False, progress=lambda p, m: None):
    root = Path(game_root)
    bkdir = root / "archives_win64" / "_thaimod_backup"
    man = bkdir / "manifest.json"
    if not man.exists() or not _backup_matches(root):
        return False
    m = json.loads(man.read_text())
    a = root / "archives_win64"
    sa, st = a / (m["str_arc"] + ".arc"), a / (m["str_arc"] + ".tab")
    ga, gt = a / (m["gfx_arc"] + ".arc"), a / (m["gfx_arc"] + ".tab")
    if not quiet:
        progress(20, f"คืนค่า {sa.stem}...")
    # strings: truncate + restore tab
    with open(sa, "r+b") as f:
        f.truncate(m["clean_str"])
    st.write_bytes((bkdir / "str.tab.bak").read_bytes())
    if not quiet:
        progress(60, f"คืนค่า {ga.stem} (ฟอนต์/โลโก้)...")
    # font/logo: restore logo bytes + truncate font + restore tab
    logo_orig = (bkdir / "logo_orig.bin").read_bytes()
    with open(ga, "r+b") as f:
        f.seek(m["logo_off"]); f.write(logo_orig)
        f.truncate(m["clean_gfx"])
    gt.write_bytes((bkdir / "gfx.tab.bak").read_bytes())
    # remove backup
    for p in bkdir.glob("*"):
        p.unlink()
    bkdir.rmdir()
    if not quiet:
        progress(100, "ถอนการติดตั้งเรียบร้อย (คืนค่าเดิมแล้ว)")
    return True
