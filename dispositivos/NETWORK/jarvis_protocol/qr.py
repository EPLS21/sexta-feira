"""Gerador de QR Code sem dependências (modo byte, correção de erros nível M, versões 1 a 10).

Usado para o pareamento do celular: o PC mostra um QR com o link de pareamento. Implementa a norma ISO/IEC 18004:
Reed-Solomon em GF(256), padrões de posição/alinhamento/temporização, informação de formato e de versão,
e escolha da máscara pela menor penalidade.
"""
from __future__ import annotations

# (codewords de correção por bloco, [(número de blocos, codewords de dados por bloco), ...]) — nível M
_BLOCKS_M = {
    1: (10, [(1, 16)]), 2: (16, [(1, 28)]), 3: (26, [(1, 44)]), 4: (18, [(2, 32)]), 5: (24, [(2, 43)]),
    6: (16, [(4, 27)]), 7: (18, [(4, 31)]), 8: (22, [(2, 38), (2, 39)]), 9: (22, [(3, 36), (2, 37)]),
    10: (26, [(4, 43), (1, 44)]),
}
_ALIGN = {1: [], 2: [6, 18], 3: [6, 22], 4: [6, 26], 5: [6, 30], 6: [6, 34], 7: [6, 22, 38], 8: [6, 24, 42],
          9: [6, 26, 46], 10: [6, 28, 50]}
_REMAINDER = {1: 0, 2: 7, 3: 7, 4: 7, 5: 7, 6: 7, 7: 0, 8: 0, 9: 0, 10: 0}
_ECL_M = 0b00

# ---------------------------------------------------------------- GF(256) e Reed-Solomon
_EXP = [0] * 512
_LOG = [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _x
    _LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    return 0 if a == 0 or b == 0 else _EXP[_LOG[a] + _LOG[b]]


def _rs_generator(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        nxt = [0] * (len(poly) + 1)
        for j, c in enumerate(poly):
            nxt[j] ^= c
            nxt[j + 1] ^= _gf_mul(c, _EXP[i])
        poly = nxt
    return poly


def _rs_remainder(data: list[int], degree: int) -> list[int]:
    gen = _rs_generator(degree)
    rem = list(data) + [0] * degree
    for i in range(len(data)):
        coef = rem[i]
        if coef:
            for j in range(1, len(gen)):
                rem[i + j] ^= _gf_mul(gen[j], coef)
    return rem[len(data):]


# ------------------------------------------------------------------------- dados
def _capacity(version: int) -> int:
    _, groups = _BLOCKS_M[version]
    return sum(n * k for n, k in groups)


def _choose_version(nbytes: int) -> int:
    for v in range(1, 11):
        count_bits = 8 if v < 10 else 16
        if 4 + count_bits + 8 * nbytes <= 8 * _capacity(v):
            return v
    raise ValueError("Texto longo demais para o QR Code (máximo de 213 bytes).")


def _codewords(data: bytes, version: int) -> list[int]:
    count_bits = 8 if version < 10 else 16
    bits: list[int] = []

    def put(value: int, n: int) -> None:
        bits.extend((value >> (n - 1 - i)) & 1 for i in range(n))

    put(0b0100, 4)
    put(len(data), count_bits)
    for b in data:
        put(b, 8)
    total = 8 * _capacity(version)
    put(0, min(4, total - len(bits)))
    while len(bits) % 8:
        bits.append(0)
    cw = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    pad = (0xEC, 0x11)
    i = 0
    while len(cw) < _capacity(version):
        cw.append(pad[i % 2])
        i += 1
    # divide em blocos, calcula a correção e intercala
    ec_len, groups = _BLOCKS_M[version]
    blocks, pos = [], 0
    for n, k in groups:
        for _ in range(n):
            blocks.append(cw[pos:pos + k])
            pos += k
    ecs = [_rs_remainder(b, ec_len) for b in blocks]
    out = []
    for i in range(max(len(b) for b in blocks)):
        out.extend(b[i] for b in blocks if i < len(b))
    for i in range(ec_len):
        out.extend(e[i] for e in ecs)
    return out


# ------------------------------------------------------------------------ matriz
def _bch(value: int, poly: int, bits: int) -> int:
    v = value << bits
    plen = poly.bit_length()
    while v.bit_length() >= plen:
        v ^= poly << (v.bit_length() - plen)
    return (value << bits) | v


def _base(version: int):
    size = 17 + 4 * version
    m = [[False] * size for _ in range(size)]
    fixed = [[False] * size for _ in range(size)]

    def setf(r, c, val):
        m[r][c] = val
        fixed[r][c] = True

    for r0, c0 in ((0, 0), (0, size - 7), (size - 7, 0)):
        for r in range(-1, 8):
            for c in range(-1, 8):
                rr, cc = r0 + r, c0 + c
                if 0 <= rr < size and 0 <= cc < size:
                    inside = 0 <= r <= 6 and 0 <= c <= 6
                    dark = inside and (r in (0, 6) or c in (0, 6) or (2 <= r <= 4 and 2 <= c <= 4))
                    setf(rr, cc, dark)
    for i in range(8, size - 8):
        setf(6, i, i % 2 == 0)
        setf(i, 6, i % 2 == 0)
    pos = _ALIGN[version]
    for r in pos:
        for c in pos:
            if (r, c) in ((pos[0], pos[0]), (pos[0], pos[-1]), (pos[-1], pos[0])):
                continue  # sobrepõe um dos três padrões de posição
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    setf(r + dr, c + dc, max(abs(dr), abs(dc)) != 1)
    setf(size - 8, 8, True)  # módulo escuro
    # reserva as áreas de formato e versão
    for i in range(9):
        if not fixed[8][i]:
            setf(8, i, False)
        if not fixed[i][8]:
            setf(i, 8, False)
    for i in range(8):
        setf(8, size - 1 - i, False)
        if not fixed[size - 1 - i][8]:
            setf(size - 1 - i, 8, False)
    if version >= 7:
        for i in range(6):
            for j in range(3):
                setf(i, size - 11 + j, False)
                setf(size - 11 + j, i, False)
    return m, fixed


def _place(m, fixed, cw: list[int], version: int) -> None:
    size = len(m)
    bits = [(b >> (7 - i)) & 1 for b in cw for i in range(8)] + [0] * _REMAINDER[version]
    idx, upward, col = 0, True, size - 1
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for r in rows:
            for c in (col, col - 1):
                if not fixed[r][c]:
                    m[r][c] = bool(bits[idx]) if idx < len(bits) else False
                    idx += 1
        upward = not upward
        col -= 2


_MASKS = [
    lambda r, c: (r + c) % 2 == 0, lambda r, c: r % 2 == 0, lambda r, c: c % 3 == 0,
    lambda r, c: (r + c) % 3 == 0, lambda r, c: (r // 2 + c // 3) % 2 == 0,
    lambda r, c: (r * c) % 2 + (r * c) % 3 == 0, lambda r, c: ((r * c) % 2 + (r * c) % 3) % 2 == 0,
    lambda r, c: ((r + c) % 2 + (r * c) % 3) % 2 == 0,
]


def _apply_mask(m, fixed, mask: int):
    f = _MASKS[mask]
    return [[m[r][c] ^ (not fixed[r][c] and f(r, c)) for c in range(len(m))] for r in range(len(m))]


def _draw_format(m, mask: int, version: int) -> None:
    size = len(m)
    fmt = _bch((_ECL_M << 3) | mask, 0x537, 10) ^ 0x5412
    bit = [(fmt >> i) & 1 for i in range(15)]  # bit[0] = menos significativo
    # cópia 1, ao redor do padrão superior esquerdo
    for i in range(6):
        m[i][8] = bool(bit[i])
    m[7][8] = bool(bit[6])
    m[8][8] = bool(bit[7])
    m[8][7] = bool(bit[8])
    for i in range(9, 15):
        m[8][14 - i] = bool(bit[i])
    # cópia 2, dividida entre os outros dois padrões
    for i in range(8):
        m[8][size - 1 - i] = bool(bit[i])
    for i in range(8, 15):
        m[size - 15 + i][8] = bool(bit[i])
    m[size - 8][8] = True
    if version >= 7:
        ver = _bch(version, 0x1F25, 12)
        for i in range(18):
            b = bool((ver >> i) & 1)
            a, bpos = size - 11 + i % 3, i // 3
            m[a][bpos] = b
            m[bpos][a] = b


def _penalty(m) -> int:
    size, score = len(m), 0
    for grid in (m, [list(col) for col in zip(*m)]):
        for row in grid:
            run, prev = 0, None
            for v in row:
                if v == prev:
                    run += 1
                else:
                    if run >= 5:
                        score += run - 2
                    run, prev = 1, v
            if run >= 5:
                score += run - 2
            line = "".join("1" if v else "0" for v in row)
            score += 40 * (line.count("10111010000") + line.count("00001011101"))
    for r in range(size - 1):
        for c in range(size - 1):
            v = m[r][c]
            if v == m[r][c + 1] == m[r + 1][c] == m[r + 1][c + 1]:
                score += 3
    dark = sum(map(sum, m))
    score += 10 * (abs(dark * 20 - size * size * 10) // (size * size))
    return score


def encode(text: str) -> list[list[bool]]:
    """Texto -> matriz de módulos (True = escuro), sem a margem."""
    data = text.encode("utf-8")
    version = _choose_version(len(data))
    base, fixed = _base(version)
    _place(base, fixed, _codewords(data, version), version)
    best = None
    for mask in range(8):
        cand = _apply_mask(base, fixed, mask)
        _draw_format(cand, mask, version)
        p = _penalty(cand)
        if best is None or p < best[0]:
            best = (p, cand)
    return best[1]


def to_svg(text: str, module: int = 8, border: int = 4, dark: str = "#04121c", light: str = "#ffffff") -> str:
    """SVG pronto para exibir (com a margem branca exigida pelos leitores)."""
    m = encode(text)
    n = len(m) + 2 * border
    path = "".join(f"M{c + border},{r + border}h1v1h-1z" for r, row in enumerate(m) for c, v in enumerate(row) if v)
    px = n * module
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {n} {n}" width="{px}" height="{px}" '
            f'shape-rendering="crispEdges"><rect width="{n}" height="{n}" fill="{light}"/>'
            f'<path d="{path}" fill="{dark}"/></svg>')
