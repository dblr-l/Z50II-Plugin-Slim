#!/usr/bin/env python3
"""Unicorn & build tests for Z50II C1.03 smooth Battery Percentage / five-bar HUD.

Covers:
- Combo build pure-RO, hooks, NOPs, EVF fixes, profile conversions, slot 0x12B,
  Setup Menu item and clean zplugin replay.
- LUT seeding, asymmetric EMA hysteresis, zero touch of 0xC0..0xC3 state.
- Charge% text colors and invalid voltage fallback.
- Setup Menu Bars persistence in 0x0F0B bit 1 without disturbing other features.
- Five-bar geometry, 0..5 fill mapping, green/red/gray palette indices.
- Theme-dependent runtime rect selection, EVF flush routing, invalid rect guards,
  missing view table pointers, out-of-range view IDs, and empty-bar fallback.
"""
from __future__ import annotations

import struct
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from z502patch import builder, zplugin  # noqa: E402
from z502patch.linker import parse_sections  # noqa: E402

STOP = 0x50000000
STACK_TOP = 0x60008000

STYLE_WORDS_VA = 0x0A034015F8
SLOT_298_BUF_VA = 0x0A0340D442
BATT_MV_VA = 0x0A03CAF3EC
HUD_BG_THEME_VA = 0x0A034145D9
HUD_WARM_MODE_VA = 0x0A03413D3B
HUD_VIEW_TABLE_VA = 0x429AE658
VIEW_MEM_BASE = 0x429AE000
VIEW_ENTRY_BASE = 0x429AE800
VIEW_ITEMS_BASE = 0x429B0000
HUD_TEXT_DRAW_VA = 0x4042B620
OSD_DRAW_RECT_VA = 0x4042B088
OSD_FLUSH_VA = 0x403FF198
WORD1_VA = 0x0A03E6A1C4
GATE_STATE_VA = 0x0A0340BF28

GREEN = 0x32
RED = 0x37
GRAY = 0x4E
BAR_W = 10
BAR_H = 24
BAR_GAP = 6
BARS = 5
TOTAL_W = BARS * BAR_W + (BARS - 1) * BAR_GAP


def _read_cstr(uc, va: int, limit: int = 16) -> str:
    raw = bytes(uc.mem_read(va, limit))
    nul = raw.find(b"\x00")
    return raw[:nul if nul >= 0 else limit].decode("ascii", errors="replace")


def _view_entry(vid: int) -> int:
    return VIEW_ENTRY_BASE + vid * 0x40


def _view_items(vid: int) -> int:
    return VIEW_ITEMS_BASE + vid * 0x200


def _item2(vid: int) -> int:
    return _view_items(vid) + 2 * 0x50


def _set_view_rects(uc, vid: int, normal_rect, info_rect=None) -> None:
    entry = _view_entry(vid)
    items = _view_items(vid)
    uc.mem_write(HUD_VIEW_TABLE_VA + vid * 8, struct.pack("<Q", entry))
    uc.mem_write(entry + 8, struct.pack("<Q", items))
    item2 = _item2(vid)
    uc.mem_write(item2 + 0x04, struct.pack("<4H", *normal_rect))
    uc.mem_write(item2 + 0x14, struct.pack("<4H", *(info_rect or normal_rect)))


def _expected_bars(rect, filled: int, fill_color: int):
    x0, y0, x1, y1 = rect
    xs = x0 + ((x1 - x0) - TOTAL_W) // 2
    ys = y0 + ((y1 - y0) - BAR_H) // 2
    out = []
    for i in range(BARS):
        bx = xs + i * (BAR_W + BAR_GAP)
        color = fill_color if i < filled else GRAY
        out.append(("rect", (bx, ys, bx + BAR_W, ys + BAR_H), color))
    return out


def _make_uc(elf_bytes: bytes):
    from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM, UC_HOOK_CODE
    from unicorn.arm64_const import (
        UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2, UC_ARM64_REG_X3,
        UC_ARM64_REG_X4, UC_ARM64_REG_LR, UC_ARM64_REG_PC, UC_ARM64_REG_SP,
    )

    uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    uc.mem_map(0x401B0000, 0x40000)
    for va, data in parse_sections(elf_bytes):
        uc.mem_write(va, data)

    for base in (0x403FF000, 0x4042B000, STOP):
        uc.mem_map(base, 0x1000)
        uc.mem_write(base, b"\xC0\x03\x5F\xD6" * 0x400)

    for base, sz in (
        (0x0A03401000, 0x15000),
        (0x0A03CAF000, 0x1000),
        (0x0A03E6A000, 0x1000),
        (VIEW_MEM_BASE, 0x6000),
        (0x60000000, 0x10000),
    ):
        uc.mem_map(base, sz)

    uc.mem_write(STYLE_WORDS_VA + 0x12A * 24 + 8, struct.pack("<Q", SLOT_298_BUF_VA))

    draws: list[tuple[int, int, int, str, int]] = []
    osd: list[tuple] = []

    def on_code(u, addr, _size, _ud):
        if addr == HUD_TEXT_DRAW_VA:
            grp = u.reg_read(UC_ARM64_REG_X0) & 0xFFFFFFFF
            vid = u.reg_read(UC_ARM64_REG_X1) & 0xFFFFFFFF
            idx = u.reg_read(UC_ARM64_REG_X2) & 0xFFFFFFFF
            txt = _read_cstr(u, u.reg_read(UC_ARM64_REG_X3))
            col = u.reg_read(UC_ARM64_REG_X4) & 0xFFFFFFFF
            draws.append((grp, vid, idx, txt, col))
            u.reg_write(UC_ARM64_REG_PC, u.reg_read(UC_ARM64_REG_LR))
        elif addr == OSD_DRAW_RECT_VA:
            ptr = u.reg_read(UC_ARM64_REG_X0)
            col = u.reg_read(UC_ARM64_REG_X1) & 0xFFFFFFFF
            rect = struct.unpack("<4h", bytes(u.mem_read(ptr, 8)))
            osd.append(("rect", rect, col))
            u.reg_write(UC_ARM64_REG_PC, u.reg_read(UC_ARM64_REG_LR))
        elif addr == OSD_FLUSH_VA:
            is_evf = u.reg_read(UC_ARM64_REG_X0) & 0xFFFFFFFF
            osd.append(("flush", is_evf))
            u.reg_write(UC_ARM64_REG_PC, u.reg_read(UC_ARM64_REG_LR))

    for addr in (HUD_TEXT_DRAW_VA, OSD_DRAW_RECT_VA, OSD_FLUSH_VA):
        uc.hook_add(UC_HOOK_CODE, on_code, begin=addr, end=addr + 4)

    def call(fn_va: int, *args: int) -> int:
        uc.reg_write(UC_ARM64_REG_SP, STACK_TOP)
        uc.reg_write(UC_ARM64_REG_LR, STOP)
        for i, val in enumerate(args):
            uc.reg_write(UC_ARM64_REG_X0 + i, val)
        uc.emu_start(fn_va, STOP, count=2_000_000)
        assert uc.reg_read(UC_ARM64_REG_PC) == STOP
        return uc.reg_read(UC_ARM64_REG_X0)

    return uc, draws, osd, call


def main() -> int:
    pkg = builder.firmware_package()
    stock = builder.resolve_stock(pkg).read_bytes()
    with tempfile.TemporaryDirectory() as td:
        manifest = builder.build(stock=stock, preset="combo", out_dir=Path(td), dry_run=False)
        elf_bytes = Path(manifest["_paths"]["elf"]).read_bytes()
        zblob = Path(manifest["_paths"]["zplugin"]).read_bytes()
        candidate = zplugin.replay(zblob, stock)

        assert not parse_sections(elf_bytes, wanted=(".data", ".bss"))
        assert manifest["runtime"]["payload_bytes"] <= 261888
        assert manifest["verification"]["ok"] is True
        assert manifest["features"] == [
            "gate", "fwver", "shutter_sound", "raw_precapture", "battery_pct",
            "lens_hud", "frame_guides", "ai_models", "video_orient", "gyro_gcsv", "video_bitrate",
        ]
        assert len(manifest["hooks"]) == 27
        assert [m["id"] for m in manifest["menu_items"]] == [
            "shutter_sound", "shutter_sd_more", "shutter_volume",
            "raw_precapture", "raw_precap_burst", "battery_pct",
            "lens_hud", "frame_guides",
            "ai_bird", "ai_other",
            "video_orient", "gyro_gcsv", "video_bitrate",
        ]
        assert manifest["menu_items"][5]["target"] == "setup"
        batt_menu = manifest["menu_items"][5]
        print("battery menu entry:", {k: batt_menu[k] for k in batt_menu if k in ("id", "title", "options", "short_options", "options_zh")})
        for slot_va in (0x0A02837BC4, 0x0A02837D54, 0x0A02837EE4, 0x0A02838074):
            off = slot_va - 0x0A02808000 + 0x04856000
            assert struct.unpack_from("<I", candidate, off)[0] == 0x12B
        print(
            f"PASS 0: combo pure-RO ({manifest['runtime']['payload_bytes']} B), hooks/menu/slot patches OK"
        )

        syms = {k: int(v, 16) for k, v in manifest["runtime"]["symbols"].items()}
        uc, draws, osd, call = _make_uc(elf_bytes)
        draw_fn = syms["z502_battery_pct_draw"]
        pick_fn = syms["z502_battery_pct_menu_pick"]
        get_fn = syms["z502_battery_pct_menu_get"]

        view_rects = {
            0x15: (628, 394, 716, 426),
            0x16: (1138, 919, 1226, 951),
            0x17: (628, 340, 716, 372),
            0x18: (628, 284, 716, 316),
        }
        for vid, rect in view_rects.items():
            _set_view_rects(uc, vid, rect, rect)

        sentinel = bytes((i * 37 + 11) & 0xFF for i in range(204))
        uc.mem_write(GATE_STATE_VA, sentinel)

        def draw(view_id: int):
            draws.clear()
            osd.clear()
            call(draw_fn, view_id)

        def draw_fresh(mv: int, view_id: int):
            uc.mem_write(SLOT_298_BUF_VA, b"\x00" * 51)
            uc.mem_write(BATT_MV_VA, struct.pack("<I", mv))
            draw(view_id)

        uc.mem_write(WORD1_VA, struct.pack("<I", 0))
        uc.mem_write(HUD_BG_THEME_VA, b"\x00")
        uc.mem_write(HUD_WARM_MODE_VA, b"\x00")

        # PASS 1: LUT seed and exact text formatting in Charge% mode
        draw_fresh(8200, 0x15)
        assert draws[-1] == (0xC, 0x15, 2, "100%", 0x3A)
        assert osd == []
        assert bytes(uc.mem_read(GATE_STATE_VA, 204)) == sentinel, "0xC0..0xC3 corrupted"

        draw_fresh(7700, 0x16)
        assert draws[-1] == (0xC, 0x16, 2, " 70%", 0x3A)
        assert osd == []
        print("PASS 1: LUT seed (100% / 70%) + zero touch to 0xC0..0xC3 RAM")

        # PASS 2: EMA hysteresis and red low-voltage color in text mode
        uc.mem_write(BATT_MV_VA, struct.pack("<I", 7580))
        for _ in range(5):
            draw(0x16)
        assert draws[-1][3] == " 70%"
        draw(0x16)
        assert draws[-1][3] == " 69%"

        draw_fresh(6700, 0x17)
        assert draws[-1][4] == 0x3A
        uc.mem_write(BATT_MV_VA, struct.pack("<I", 6400))
        draw(0x17)
        assert draws[-1][4] == 0x37
        draw_fresh(6400, 0x17)
        assert draws[-1][3] == "  5%" and draws[-1][4] == 0x37
        print("PASS 2: EMA + hysteresis + <6500 mV text mode pure red 0x37")

        # PASS 3: theme/warm colors and invalid voltage fallback in text mode
        draw_fresh(7830, 0x18)
        uc.mem_write(HUD_BG_THEME_VA, b"\x02")
        uc.mem_write(HUD_WARM_MODE_VA, b"\x00")
        draw(0x18)
        assert draws[-1][4] == 0x1B
        uc.mem_write(HUD_WARM_MODE_VA, b"\x01")
        draw(0x18)
        assert draws[-1][4] == 0x35
        draw_fresh(6400, 0x18)
        assert draws[-1][4] == 0x37
        uc.mem_write(HUD_BG_THEME_VA, b"\x00")
        uc.mem_write(HUD_WARM_MODE_VA, b"\x00")
        draw_fresh(0, 0x15)
        assert draws[-1] == (0xC, 0x15, 2, "---%", 0x3A) and osd == []
        draw_fresh(10000, 0x15)
        assert draws[-1] == (0xC, 0x15, 2, "---%", 0x3A) and osd == []
        print("PASS 3: theme/warm colors and invalid voltage fallback in text mode")

        # PASS 4: menu switch to Bars, persistence, geometry, other bits untouched
        call(syms["z502_persist_set_field"], 2, 0x3, 17 & 0x3)
        call(syms["z502_persist_set_field"], 5, 0x7, (17 >> 2) & 0x7)
        call(syms["z502_persist_set_field"], 4, 0x1, 1)
        call(syms["z502_persist_set_field"], 8, 0x7, 3)
        call(syms["z502_persist_set_field"], 11, 0x1, 0)
        call(syms["z502_persist_set_field"], 12, 0x1, 1)
        assert call(get_fn) == 0
        call(pick_fn, 1)
        assert call(get_fn) == 1
        assert call(syms["z502_persist_get_field"], 1, 0x1, 0) == 1

        draw_fresh(7840, 0x15)
        assert draws == [(0xC, 0x15, 2, "", 0x3A)]
        expected = _expected_bars(view_rects[0x15], 4, GREEN) + [("flush", 0)]
        assert osd == expected, f"osd mismatch: {osd} vs {expected}"
        rects = [e[1] for e in osd if e[0] == "rect"]
        assert len(rects) == 5
        assert rects[0] == (635, 398, 645, 422)
        assert rects[-1] == (699, 398, 709, 422)
        for (bx0, by0, bx1, by1) in rects:
            assert 628 <= bx0 < bx1 <= 716 and 394 <= by0 < by1 <= 426
        assert bytes(uc.mem_read(GATE_STATE_VA, 204)) == sentinel

        lo = call(syms["z502_persist_get_field"], 2, 0x3, 0)
        hi = call(syms["z502_persist_get_field"], 5, 0x7, 0)
        vol = call(syms["z502_persist_get_field"], 8, 0x7, 0)
        pre_en = call(syms["z502_persist_get_field"], 11, 0x1, 1)
        pre_cfg = call(syms["z502_persist_get_field"], 12, 0x1, 0)
        assert ((hi << 2) | lo) == 17 and vol == 3 and pre_en == 0 and pre_cfg == 1
        print("PASS 4: Bars mode menu, reboot reload, geometry and 0x0F0B bit persistence OK")

        # PASS 5: bar fill mapping 0..5 and low-voltage red fill
        cases = (
            (6150, 0, GREEN),
            (6380, 1, RED),
            (6400, 1, RED),
            (6500, 1, GREEN),
            (6580, 1, GREEN),
            (6920, 1, GREEN),
            (7050, 2, GREEN),
            (7250, 2, GREEN),
            (7330, 2, GREEN),
            (7400, 3, GREEN),
            (7580, 3, GREEN),
            (7640, 4, GREEN),
            (7830, 4, GREEN),
            (7900, 5, GREEN),
            (8200, 5, GREEN),
        )
        for mv, filled, fill_color in cases:
            draw_fresh(mv, 0x15)
            assert draws == [(0xC, 0x15, 2, "", 0x3A)], (mv, draws)
            exp = _expected_bars(view_rects[0x15], filled, fill_color) + [("flush", 0)]
            assert osd == exp, f"mv {mv}: {osd} vs {exp}"
        print("PASS 5: five-bar mapping (0/1/2/3/4/5) + green/red/gray palette OK")

        # Invalid voltage in Bars mode paints five gray cells
        for bad_mv in (0, 10000):
            draw_fresh(bad_mv, 0x16)
            assert draws == [(0xC, 0x16, 2, "", 0x3A)]
            exp = _expected_bars(view_rects[0x16], 0, GREEN) + [("flush", 0)]
            assert osd == exp, f"bad mv {bad_mv}: {osd}"
        print("PASS 6: invalid voltage in Bars mode -> five gray cells")

        # PASS 7: theme-dependent rect selection and EVF flush routing
        uc.mem_write(HUD_BG_THEME_VA, b"\x01")
        draw_fresh(8200, 0x16)
        exp = _expected_bars(view_rects[0x16], 5, GREEN) + [("flush", 1)]
        assert osd == exp, f"EVF theme1: {osd}"
        assert draws == [(0xC, 0x16, 2, "", 0x3A)]

        info_rect_17 = (388, 582, 476, 614)
        _set_view_rects(uc, 0x17, view_rects[0x17], info_rect_17)
        uc.mem_write(HUD_BG_THEME_VA, b"\x02")
        draw_fresh(8200, 0x17)
        exp = _expected_bars(info_rect_17, 5, GREEN) + [("flush", 0)]
        assert osd == exp, f"theme2 uses info rect: {osd}"

        uc.mem_write(HUD_BG_THEME_VA, b"\x00")
        draw_fresh(8200, 0x17)
        exp = _expected_bars(view_rects[0x17], 5, GREEN) + [("flush", 0)]
        assert osd == exp, f"theme0 uses normal rect: {osd}"
        print("PASS 7: theme 0/1 normal rect + theme 2 info rect + EVF flush routing OK")

        # PASS 8: defensive guards for missing table, missing items, bad rects, bad view
        vid = 0x18
        saved_entry = _view_entry(vid)
        saved_items = _view_items(vid)
        uc.mem_write(HUD_BG_THEME_VA, b"\x00")

        uc.mem_write(HUD_VIEW_TABLE_VA + vid * 8, struct.pack("<Q", 0))
        draw_fresh(8200, vid)
        assert draws == [(0xC, vid, 2, "", 0x3A)] and osd == []

        uc.mem_write(HUD_VIEW_TABLE_VA + vid * 8, struct.pack("<Q", saved_entry))
        uc.mem_write(saved_entry + 8, struct.pack("<Q", 0))
        draw_fresh(8200, vid)
        assert draws == [(0xC, vid, 2, "", 0x3A)] and osd == []

        uc.mem_write(saved_entry + 8, struct.pack("<Q", saved_items))
        uc.mem_write(_item2(vid) + 0x04, struct.pack("<4H", 0, 0, 0, 0))
        draw_fresh(8200, vid)
        assert draws == [(0xC, vid, 2, "", 0x3A)] and osd == []

        uc.mem_write(_item2(vid) + 0x04, struct.pack("<4H", 0, 0, TOTAL_W - 1, 32))
        draw_fresh(8200, vid)
        assert draws == [(0xC, vid, 2, "", 0x3A)] and osd == []

        uc.mem_write(_item2(vid) + 0x04, struct.pack("<4H", 0, 0, 88, BAR_H - 1))
        draw_fresh(8200, vid)
        assert draws == [(0xC, vid, 2, "", 0x3A)] and osd == []

        uc.mem_write(_item2(vid) + 0x04, struct.pack("<4H", 10, 20, 10 + TOTAL_W, 20 + BAR_H))
        draw_fresh(8200, vid)
        exp = _expected_bars((10, 20, 10 + TOTAL_W, 20 + BAR_H), 5, GREEN) + [("flush", 0)]
        assert osd == exp, f"exact fit rect: {osd}"

        _set_view_rects(uc, vid, view_rects[vid], view_rects[vid])
        for bad_view in (0x14, 0x20):
            draw_fresh(8200, bad_view)
            assert draws == [(0xC, bad_view, 2, "", 0x3A)] and osd == []

        slot_ptr_va = STYLE_WORDS_VA + 0x12A * 24 + 8
        saved_ptr = bytes(uc.mem_read(slot_ptr_va, 8))
        uc.mem_write(slot_ptr_va, struct.pack("<Q", 0))
        assert call(get_fn) == 1
        draw_fresh(8200, 0x15)
        exp = _expected_bars(view_rects[0x15], 5, GREEN) + [("flush", 0)]
        assert osd == exp, f"null state fallback: {osd}"
        call(pick_fn, 0)
        assert call(get_fn) == 0
        uc.mem_write(slot_ptr_va, saved_ptr)
        call(pick_fn, 1)
        assert call(get_fn) == 1
        print("PASS 8: missing pointers, null state, bad rects/views, exact-fit boundary guards OK")

        # PASS 9: switch back to Charge% clears OSD drawing and restores text path
        call(pick_fn, 0)
        draw_fresh(8200, 0x15)
        assert draws == [(0xC, 0x15, 2, "100%", 0x3A)] and osd == []
        uc.mem_write(BATT_MV_VA, struct.pack("<I", 6920))
        draw(0x15)
        assert draws == [(0xC, 0x15, 2, " 20%", 0x3A)] and osd == []
        print("PASS 9: switch back to Charge% text path + large step snap OK")

    print("BATTERY PCT TESTS OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())