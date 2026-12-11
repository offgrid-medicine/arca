"""QR Code generation for the credential-reset page — pure stdlib.

The arca-people service must stay dependency-light (authlib is the wave's
only new dependency), so the QR code on the credential-reset page is
generated here rather than by a packaged encoder. Scope is deliberately
narrow — byte mode, error-correction level L, versions 1-10, and a FIXED
mask (0): the QR specification permits an encoder to choose any data mask,
so fixing one keeps this small and deterministic without leaving the
standard. Known-answer tests (reference matrices generated with the `segno`
encoder at development time, embedded in tests/test_people.py) pin the
whole pipeline: encoding, Reed-Solomon ECC, block interleaving, function
patterns, format and version information.

The reset links rendered here are LAN URLs of at most ~120 bytes, far
inside level-L capacity (up to 271 data bytes at v10) with generous
headroom for longer tokens.
"""

from __future__ import annotations


class QrCapacityError(ValueError):
    """The content does not fit in the largest supported symbol (v10-L)."""


# Error-correction level L, versions 1-10: ECC codewords per block and the
# data-codeword size of each block (the spec's tables, level L only).
_LEVEL_L = {
    1: (7, [19]),
    2: (10, [34]),
    3: (15, [55]),
    4: (20, [80]),
    5: (26, [108]),
    6: (18, [68, 68]),
    7: (20, [78, 78]),
    8: (24, [97, 97]),
    9: (30, [116, 116]),
    10: (18, [68, 68, 69, 69]),
}

# Byte-mode data capacity (payload bytes) per version at level L.
_CAPACITY = {
    1: 17,
    2: 32,
    3: 53,
    4: 78,
    5: 106,
    6: 134,
    7: 154,
    8: 192,
    9: 230,
    10: 271,
}

# Alignment-pattern center coordinates per version (none at v1).
_ALIGNMENT = {
    1: (),
    2: (6, 18),
    3: (6, 22),
    4: (6, 26),
    5: (6, 30),
    6: (6, 34),
    7: (6, 22, 38),
    8: (6, 24, 42),
    9: (6, 26, 46),
    10: (6, 28, 50),
}

_MASK = 0  # the fixed data mask (spec-legal; see module docstring)


def _gf_tables():
    exp = [0] * 512
    log = [0] * 256
    x = 1
    for i in range(255):
        exp[i] = x
        log[x] = i
        x <<= 1
        if x & 0x100:
            x ^= 0x11D  # the QR field polynomial x^8+x^4+x^3+x^2+1
    for i in range(255, 512):
        exp[i] = exp[i - 255]
    return exp, log


_EXP, _LOG = _gf_tables()


def _mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _EXP[_LOG[a] + _LOG[b]]


def _poly_mul(p: list[int], q: list[int]) -> list[int]:
    out = [0] * (len(p) + len(q) - 1)
    for i, a in enumerate(p):
        for j, b in enumerate(q):
            out[i + j] ^= _mul(a, b)
    return out


def _rs_generator(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        poly = _poly_mul(poly, [1, _EXP[i]])
    return poly


def _rs_ecc(data: list[int], degree: int) -> list[int]:
    """Reed-Solomon ECC codewords for `data` (generator of `degree`)."""
    gen = _rs_generator(degree)
    work = list(data) + [0] * degree
    for i in range(len(data)):
        coef = work[i]
        if coef:
            for j, g in enumerate(gen):
                work[i + j] ^= _mul(g, coef)
    return work[-degree:]


def _encode_data(content: bytes, version: int) -> list[int]:
    """Mode/count/payload bits plus terminator and pad bytes, as codewords."""
    capacity = sum(_LEVEL_L[version][1])
    bits: list[int] = []

    def append(value: int, width: int) -> None:
        bits.extend((value >> (width - 1 - i)) & 1 for i in range(width))

    append(0b0100, 4)  # byte mode
    append(len(content), 8 if version <= 9 else 16)
    for byte in content:
        append(byte, 8)
    append(0, min(4, capacity * 8 - len(bits)))  # terminator
    # Zero-pad to the next codeword boundary. When the stream is already
    # aligned this adds a full zero byte — matching the reference encoder
    # (segno) byte-for-byte; the byte is inert padding that every decoder
    # skips (they stop reading at the terminator).
    bits.extend([0] * (8 - len(bits) % 8))
    pad = [0xEC, 0x11]
    i = 0
    while len(bits) < capacity * 8:
        append(pad[i % 2], 8)
        i += 1
    return [int("".join(map(str, bits[j : j + 8])), 2)
            for j in range(0, len(bits), 8)]


def _bch_format_bits() -> list[int]:
    """15 format bits for (level L, fixed mask) — BCH(15,5) + format XOR."""
    data = (0b01 << 3) | _MASK  # level L = 01, 3 mask bits
    value = data << 10
    generator = 0b10100110111
    for i in range(14, 9, -1):
        if value >> i & 1:
            value ^= generator << (i - 10)
    return [((data << 10 | value) ^ 0b101010000010010) >> (14 - i) & 1
            for i in range(15)]


def _version_info(version: int) -> int:
    """18 version-info bits (BCH(18,6)) for versions >= 7, as an integer."""
    value = version << 12
    generator = 0x1F25
    for i in range(17, 11, -1):
        if value >> i & 1:
            value ^= generator << (i - 12)
    return version << 12 | value


def _draw_function_patterns(size: int, version: int):
    """Return (modules, is_function): finder/separator, timing, alignment,
    the dark module, and reserved format/version-info areas."""
    modules = [[False] * size for _ in range(size)]
    is_function = [[False] * size for _ in range(size)]

    def set_module(r: int, c: int, value: bool) -> None:
        modules[r][c] = value
        is_function[r][c] = True

    def finder(top: int, left: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = top + dr, left + dc
                if 0 <= r < size and 0 <= c < size:
                    in_ring = 0 <= dr <= 6 and 0 <= dc <= 6
                    dark = (
                        in_ring
                        and (dr in (0, 6) or dc in (0, 6)
                             or (2 <= dr <= 4 and 2 <= dc <= 4))
                    )
                    set_module(r, c, dark)

    finder(0, 0)
    finder(0, size - 7)
    finder(size - 7, 0)

    # Timing patterns (row 6 / column 6, between the finders).
    for i in range(8, size - 8):
        set_module(6, i, i % 2 == 0)
        set_module(i, 6, i % 2 == 0)

    # Alignment patterns at every coordinate pair except the three that
    # would overlap a finder pattern.
    positions = _ALIGNMENT[version]
    for r in positions:
        for c in positions:
            if (r == 6 and c == 6) or (r == 6 and c == positions[-1]) or (
                r == positions[-1] and c == 6
            ):
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    set_module(r + dr, c + dc,
                               max(abs(dr), abs(dc)) != 1)

    # Dark module.
    set_module(4 * version + 9, 8, True)

    # Format-info areas (values are fixed by the fixed mask, written below).
    format_bits = _bch_format_bits()
    for i in range(15):
        # Around the top-left finder: (8, 0..5), (8, 7), (8, 8), (7, 8), (5..0, 8).
        if i < 6:
            set_module(8, i, bool(format_bits[i]))
        elif i < 8:
            set_module(8, i + 1, bool(format_bits[i]))
        elif i == 8:
            set_module(7, 8, bool(format_bits[i]))
        else:
            set_module(14 - i, 8, bool(format_bits[i]))
    for i in range(8):
        set_module(size - 1 - i, 8, bool(format_bits[i]))
    for i in range(8):
        set_module(8, size - 8 + i, bool(format_bits[7 + i]))

    # Version info (v >= 7): LSB-first into the bottom-left 3x6 block and
    # the top-right 6x3 block.
    if version >= 7:
        info = _version_info(version)
        for i in range(6):
            bit1 = (info >> (i * 3)) & 1
            bit2 = (info >> (i * 3 + 1)) & 1
            bit3 = (info >> (i * 3 + 2)) & 1
            set_module(size - 11, i, bool(bit1))
            set_module(size - 10, i, bool(bit2))
            set_module(size - 9, i, bool(bit3))
            set_module(i, size - 11, bool(bit1))
            set_module(i, size - 10, bool(bit2))
            set_module(i, size - 9, bool(bit3))

    return modules, is_function


def _place_data(modules, is_function, bits) -> None:
    size = len(modules)
    index = 0
    upward = True
    col = size - 1
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for r in rows:
            for c in (col, col - 1):
                if not is_function[r][c]:
                    modules[r][c] = index < len(bits) and bool(bits[index])
                    index += 1
        upward = not upward
        col -= 2


def qr_matrix(content: str | bytes) -> list[list[bool]]:
    """The symbol for `content` as a matrix of dark/light modules
    (index [row][col], True = dark). Byte mode, level L, fixed mask."""
    data = content.encode("utf-8") if isinstance(content, str) else content
    version = next(
        (v for v in sorted(_CAPACITY) if len(data) <= _CAPACITY[v]), None
    )
    if version is None:
        raise QrCapacityError(
            f"content is {len(data)} bytes; the largest supported QR symbol "
            f"(version 10, level L) holds {_CAPACITY[10]} bytes"
        )
    ec_len, block_sizes = _LEVEL_L[version]

    codewords = _encode_data(data, version)
    blocks = []
    offset = 0
    for block_size in block_sizes:
        block = codewords[offset : offset + block_size]
        blocks.append((block, _rs_ecc(block, ec_len)))
        offset += block_size
    # Interleave data codewords, then ECC codewords, across blocks.
    stream: list[int] = []
    for i in range(max(len(b[0]) for b in blocks)):
        for block, _ecc in blocks:
            if i < len(block):
                stream.append(block[i])
    for i in range(ec_len):
        for _block, ecc in blocks:
            stream.append(ecc[i])
    bits = [(byte >> (7 - i)) & 1 for byte in stream for i in range(8)]

    modules, is_function = _draw_function_patterns(17 + 4 * version, version)
    _place_data(modules, is_function, bits)
    for r in range(len(modules)):
        for c in range(len(modules)):
            if not is_function[r][c] and (r + c) % 2 == 0:
                modules[r][c] = not modules[r][c]  # fixed mask 0
    return modules


def qr_svg(content: str | bytes, border: int = 4) -> str:
    """The symbol as a self-contained inline SVG (module units, crisp
    edges; the quiet zone is the `border` of light modules around it)."""
    matrix = qr_matrix(content)
    size = len(matrix) + 2 * border
    runs = []
    for r, row in enumerate(matrix):
        c = 0
        while c < len(row):
            if row[c]:
                start = c
                while c < len(row) and row[c]:
                    c += 1
                width = c - start
                runs.append(f"M{start + border} {r + border}h{width}v1h{-width}z")
            else:
                c += 1
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" '
        'shape-rendering="crispEdges">'
        f'<path d="{"".join(runs)}" fill="#000000"/></svg>'
    )
