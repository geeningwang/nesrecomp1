"""Decoders that give data blocks a content-based name and summary (used for the families in games/<slug>/blocks.json).

A decoder gets the PRG image and the block's byte range and returns (name suffix, summary), or None when the bytes do not
parse in that format. Formats are those read off the game's own reader routines (doc/code_data_split.md, "Finding the meaning").
"""
import re


def make_font(spec):
    """{tile: character} from a games/<slug>/blocks.json "_font" entry: {"ranges": [[first tile, "chars"], ...], "tiles": {"A0": "H"}}."""
    font = {}
    for first, chars in spec.get("ranges", []):
        for i, c in enumerate(chars):
            font[first + i] = c
    for k, c in spec.get("tiles", {}).items():
        font[int(k, 16)] = c
    return font


def text_of(tiles, font):
    return "".join(font.get(t, "?") for t in tiles)


def _slug(text, limit=22):
    s = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    return s[:limit].strip("_")


def _pos(addr):
    nt, off = (addr >> 10) & 3, addr & 0x3FF
    if off >= 0x3C0:
        return "attribute table of nametable %d, byte %d" % (nt, off - 0x3C0)
    return "nametable %d row %d col %d (PPU $%04X)" % (nt, off >> 5, off & 31, addr)


def ppu_text(prg, o, e, font):
    """(count, PPU address low, high, tiles...) entries, 0 ends."""
    i, ents = o, []
    while i < e and prg[i]:
        n = prg[i]
        if i + 3 + n > e + 1:
            return None
        ents.append((prg[i + 1] | (prg[i + 2] << 8), list(prg[i + 3:i + 3 + n])))
        i += 3 + n
    if not ents:
        return None
    texts = [(a, text_of(t, font)) for a, t in ents]
    wordy = [x for x in texts if sum(c.isalnum() for c in x[1]) >= 3 and x[0] < 0x3F00]
    parts = []
    for (a, t), (_, tt) in zip(texts, ents):
        if 0x3F00 <= a < 0x3F20:
            parts.append("palette %s: %s" % ("$3F00 (background)" if a < 0x3F10 else "$3F10 (sprites)", " ".join("%02X" % x for x in tt)))
        elif (a, t) in wordy:
            parts.append('"%s" at %s' % (" ".join(t.replace("?", " ").split()), _pos(a)))
        else:
            parts.append("%d tiles at %s" % (len(tt), _pos(a)))
    if wordy:
        suffix = _slug(wordy[0][1])
    elif all(0x3F00 <= a < 0x3F20 for a, _ in ents):
        suffix = "palette"
    else:
        suffix = "at_%04X" % ents[0][0]
    summary = "; ".join(parts[:4]) + ("; +%d more entries" % (len(parts) - 4) if len(parts) > 4 else "")
    return suffix, summary


def ppu_rle(prg, o, e, font):
    """(repeat, PPU address low, high, then (run length, tile) pairs, 0) entries read by sub_CF69; 0 ends the list. The run list is
    written `repeat` times, so these draw frames and filled rectangles rather than text."""
    i, ents = o, []
    while i < e and prg[i]:
        rep, addr = prg[i], prg[i + 1] | (prg[i + 2] << 8)
        j, tiles = i + 3, 0
        while j < e and prg[j]:
            tiles += prg[j]
            j += 2
        if j >= e + 1:
            return None
        ents.append((rep, addr, tiles))
        i = j + 1
    if not ents:
        return None
    parts = ["%dx %d tiles at %s" % (r, t, _pos(a)) for r, a, t in ents]
    return "at_%04X" % ents[0][1], "run-length tile pattern: " + "; ".join(parts[:3]) + ("; +%d more" % (len(parts) - 3) if len(parts) > 3 else "")


def tile_strip(prg, o, e, font):
    """(count, tiles...) entries as loc_C6FB_write_data_to_buffer reads them; 0 ends. The PPU address is the object's."""
    i, strips = o, []
    while i < e and prg[i]:
        n = prg[i]
        if i + 1 + n > e + 1:
            return None
        strips.append(list(prg[i + 1:i + 1 + n]))
        i += 1 + n
    if not strips:
        return None
    t = text_of(strips[0], font)
    if sum(c.isalnum() for c in t) >= 2 and "?" not in t:
        return _slug(t), 'draws "%s" at the object\'s PPU address%s' % (t.strip(), "" if len(strips) == 1 else " (+%d more strips)" % (len(strips) - 1))
    first = strips[0]
    return "tiles_" + "_".join("%02X" % x for x in first[:3]), "draws %d tile%s ($%s) at the object's PPU address%s" % (
        len(first), "" if len(first) == 1 else "s", " $".join("%02X" % x for x in first[:6]) + ("..." if len(first) > 6 else ""),
        "" if len(strips) == 1 else " (+%d more strips)" % (len(strips) - 1))


def ppu_block(prg, o, e, font):
    """PPU address (low, high), then count/size and data (sub_D5D9 / loc_D77A)."""
    if e - o < 3:
        return None
    addr = prg[o] | (prg[o + 1] << 8)
    return "at_%04X" % addr, "block at %s, %d bytes" % (_pos(addr), e - o)


def sound_label(prg, o, e, font, label=""):
    """Sound streams are named from their label: `_off006_ADDR_NN` is the stream of sound id $NN, `off_Fc_ADDR` the target of
    stream command $Fc (F0-F2 loop counter A, F3-F5 loop counter B, F6-F8 loop counter C, F9 jump)."""
    m = re.match(r"_?off006_[0-9A-F]{4}_([0-9A-F]{2})", label)
    if m:
        return "id_" + m.group(1).lower(), "stream of sound id $%s (sound ids are not named in the disassembly)" % m.group(1)
    m = re.match(r"off_F([0-9A-F])_", label)
    if m:
        c = int(m.group(1), 16)
        what = {0: "loop A", 1: "loop A", 2: "loop A", 3: "loop B", 4: "loop B", 5: "loop B", 6: "loop C", 7: "loop C", 8: "loop C", 9: "jump"}[c]
        counter = {"loop A": "$0161", "loop B": "$0164", "loop C": "$0167"}.get(what)
        return ("jump_target" if c == 9 else what.replace(" ", "_").lower() + "_target"), \
            ("target of stream command $F9 (jump)" if c == 9 else "target of stream command $F%X: %s with its counter at %s + X" % (c, what, counter))
    return None


DECODERS = {"ppu_text": ppu_text, "ppu_rle": ppu_rle, "tile_strip": tile_strip, "ppu_block": ppu_block, "sound_label": sound_label}
