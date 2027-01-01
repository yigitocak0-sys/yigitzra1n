"""Offline T8010 adaptations for the thin 23L781 j105a cache. Python 3.9.

All addresses below are section-relative. Pin the whole unmodified input,
then check live output regions before committing. No assembler or file I/O.
"""
import hashlib
import struct

_PC = 'com.apple.driver.AppleT8011PCIe'
_PD = 'com.apple.driver.AppleT8010PCIe'
_EM = 'com.apple.driver.AppleEmbeddedPCIE'
_G = 'com.apple.AGXG9G'
_F = 'com.apple.AGXFirmwareKextG9GRTBuddy'
_S = 'com.apple.driver.AppleSEPKeyStore'
_TV = '74f68db7d24f7fce334ac7c39adb33850e7746f431421313dd5989e40c334a16'
_IPAD = '6cbf58bc00841c3e76af9c6731a6435a788088b9497c0cd8d675b37fceb0e028'
_RET = 0xd65f03c0
_NOP = 0xd503201f


def _check(ok, label):
    if not ok:
        raise ValueError(label)


def _pin(cache, digest):
    _check(hashlib.sha256(cache.b).hexdigest() == digest,
           'unexpected thin kernelcache, expected SHA256 ' + digest)


def _section(cache, bid, name='__text'):
    segment = '__TEXT_EXEC' if name in ('__text', '__stubs') else '__TEXT'
    p = cache.parts(bid)[segment][4]
    count, = struct.unpack_from('<I', cache.b, p + 64)
    for i in range(p + 72, p + 72 + 80 * count, 80):
        if cache.b[i:i+16].rstrip(b'\0') == name.encode():
            va, n = struct.unpack_from('<QQ', cache.b, i + 32)
            off = cache.offset(va)
            _check(cache.offset(va+n-1) == off+n-1 <= len(cache.b)-1, bid)
            return va, cache.b[off:off+n]
    raise ValueError(bid + ' missing ' + name)


def _word(buf, off):
    return struct.unpack_from('<I', buf, off)[0]


def _put(buf, off, word):
    struct.pack_into('<I', buf, off, word)


def _branch(src, dst, link=False):
    delta = dst - src
    _check(delta % 4 == 0 and -(1 << 27) <= delta < 1 << 27, 'branch range')
    return (0x94000000 if link else 0x14000000) | ((delta >> 2) & 0x3ffffff)


def _commit(out, base, regions):
    writes = []
    for va, data in regions:
        p = base.offset(va)
        end = p + len(data)
        _check(end <= len(out) and out[p:end] == base.b[p:end],
               'source mismatch at section %#x' % va)
        writes.append((p, end, data))
    for p, end, data in writes:
        out[p:end] = data


def _unique(cache, bid, label):
    a, z = _section(cache, bid, '__cstring')
    _check(z.count(label) == 1, 'ambiguous PCIe label')
    return a + z.index(label)


def patch_apple_t8011_pcie_to_t8010(out: bytearray, base, donor_18) -> dict:
    """Transplant the lane selector, PHY bring-up and common register setup."""
    _pin(base, _TV)
    _pin(donor_18, _IPAD)
    a, src = _section(base, _PC)
    b, donor = _section(donor_18, _PD)
    code = bytearray(src)
    # All local B, B.cond, CBZ and TBZ destinations move by the same
    # displacement as their source, including the invalid-selector trap.
    for dst, start, size in ((0x3d58, 0x1e48, 0x50),
                             (0x3dac, 0x2004, 0x3b0),
                             (0x44ec, 0x1f28, 0xdc)):
        code[dst:dst+size] = donor[start:start+size]
    _put(code, 0x3da8, 0xd4200020)  # BRK #1 instead of donor's cold panic path

    # Translate ivars: lane configuration, controller state and two maps.
    for off, old, new, scale in ((0x3d58, 0x190, 0x1a4, 4),
                                  (0x44fc, 0x190, 0x1a4, 4),
                                  (0x3dd0, 0x198, 0x1a8, 1),
                                  (0x4568, 0x200, 0x210, 8),
                                  (0x4594, 0x1e0, 0x1f0, 8)):
        w = _word(code, off)
        _check((w >> 10 & 4095) * scale == old, 'PCIe ivar')
        _put(code, off, w + ((new-old)//scale << 10))

    # First import is the polling delay in both builds. The controller
    # helper has a direct destination in the tvOS AppleEmbeddedPCIE text.
    delay = _section(base, _PC, '__stubs')[0]
    helper = _section(base, _EM)[0] + 0x24458
    for off, original, target in ((0x3dd8, 0x5918, helper),
                                   (0x3e24, 0x5720, delay),
                                   (0x4548, 0x5720, delay)):
        donor_pc = off + (0x2004-0x3dac if off < 0x415c else 0x1f28-0x44ec)
        _check(_word(code, off) == _branch(b+donor_pc, b+original, True), 'PCIe BL')
        _put(code, off, _branch(a+off, target, True))
    for off, label in ((0x4574, b'PCIe PHY\0'), (0x45a0, b'APCIe common\0')):
        target = _unique(base, _PC, label)
        pages = (target >> 12) - ((a+off) >> 12)
        _check(-(1 << 20) <= pages < 1 << 20, 'ADRP range')
        _put(code, off, 0x90000006 | (pages & 3) << 29 | (pages >> 2 & 0x7ffff) << 5)
        _put(code, off+4, 0x910000c6 | (target & 4095) << 10)  # ADD x6,x6,lo12

    # Three ports, dispatch to relocated PHY, omit T8011-only paths,
    # select the 0x24/0x28 register pair, exit through the existing epilogue.
    for off, w in ((0x3d0c, 0x71000108 | 3 << 10),
                   (0x461c, _branch(0x461c, 0x3dac)), (0x4630, _RET),
                   (0x47e4, _mov(8, 0x24)), (0x47f0, _mov(8, 0x28)),
                   (0x4ff0, _branch(0x4ff0, 0x5088)), (0x5094, _RET)):
        _put(code, off, w)
    changed = sum(_word(code, i) != _word(src, i) for i in range(0, len(src), 4))
    _check(changed == 319, 'PCIe instruction count')
    _commit(out, base, [(a, code)])
    return {'instructions': changed, 'ports': 3}


def _mov(reg, value, shift=0, keep=False, wide=False):
    """A64 MOVZ/MOVK, with a halfword shift."""
    return (0x52800000 | int(wide) << 31 | int(keep) << 29 |
            (shift//16) << 21 | value << 5 | reg)


def _mem(reg, rn, offset, size=4, load=False):
    """A64 unsigned scaled LDR/STR."""
    return (0xb9000000 | int(size == 8) << 30 | int(load) << 22 |
            (offset//size) << 10 | rn << 5 | reg)


def _gpu_code(code):
    # G9P descriptor words at +5b8/+5c4. Remove the second sensor bank
    # (+1700/+14d8/+12d4/+12d8) and its +428 selector/setter. Retarget
    # the surviving MMIO pointer to 0x20e0c0020. Set coefficient 0.2,
    # packed fields at +8 and count at +14 (10). Units are undocumented.
    edits = {
        0x260: _mov(8, 1005), 0x268: _mov(8, 64),
        0x278: _mov(11, 0xcccd), 0x284: _mov(11, 0x3e4c, 16, True),
        0x288: _NOP, 0x28c: _NOP, 0x29c: _NOP, 0x2b4: _mov(8, 32, wide=True),
        0x2e0: _NOP, 0x2e4: _mem(11, 20, 0),
        0x2ec: _mov(8, 0x4454, 16, True, True),
        0x2f0: _mov(8, 20, 32, True, True), 0x2f8: _mov(8, 10),
        0x594: _RET,
        # Return 100.0f in s0. Reuse remaining space for the +900
        # calibration store reached from +6dc with x8 still live.
        0x5d0: _mov(8, 0x42c8, 16), 0x5d4: 0x1e270100, 0x5d8: _RET,
        0x5dc: _mov(9, 0xae14), 0x5e0: _mov(9, 0x42b0, 16, True),
        0x5ec: _mem(9, 8, 0x900), 0x5f0: _RET,
        # Floating point inputs to vtable method +948, then the 384 KiB size.
        0x660: _mov(9, 0x4427, 16, True), 0x668: _mov(9, 0x7bae),
        0x66c: _mov(9, 0x4538, 16, True), 0x6dc: _branch(0x6dc, 0x5dc),
        0x910: _mov(0, 6, 16),
    }
    # Decode family byte D0 and variant 10 or 5. Report two groups of
    # three, the count byte from register +18, and ceil(count / 4).
    topology = (
        _mem(8, 0, 0x310, 8, True), _mem(9, 8, 32, load=True),
        _mem(8, 8, 24, load=True), 0x12101d2a,  # AND w10,w9,#0xff0000
        0x7140015f | 0xd0 << 10, 0x54000001 | ((0xac8-0xa98)//4 << 5),
        0x53083d29, 0x7100013f | 10 << 10,  # UBFX w9,w9,8,8 / CMP
        0x7a451924, 0x54000001 | ((0xac8-0xaa8)//4 << 5),  # CCMP / B.NE
        0x0f000460, 0xfd001020,  # MOVI v0.2s,#3 / STR d0,[x1,#32]
        0x53083d08, _mem(8, 1, 48), 0x11000d08, 0x53027d08,
        _mem(8, 1, 68), _RET)
    edits.update((0xa84 + 4*i, w) for i, w in enumerate(topology))
    for off, word in edits.items():
        _put(code, 0x4d000 + off, word)
    return len(edits)


def _gpu_tables(data, donor):
    # Typed G9P calibration values from 22H401 AGXG9P.__TEXT.__const.
    # The standalone two-argument API synthesizes IEEE binary32 values.
    # The combined path reads and verifies the corresponding donor tables.
    tables = (
        (0x268, 0x2b8, 'I', (3,)),  # packed descriptor group count
        (0x270, 0x2a0, '2f', (62.34, 72.06)),  # +8f8
        (0x6e0, 0x720, '8f', (20.84247017, 14.26859474, 17.03123474,
                              23.55078125, -198.00868225, 34.94639587,
                              -0.958738983, 7.74104214)),  # +848
        (0x704, 0x714, '3f', (33.57, 37.68, 51.74)),  # +8ec
        (0x2aa8, 0x2380, '2I', (3, 3)),  # topology pair
    )
    for dst, src, fmt, fields in tables:
        value = struct.pack('<' + fmt, *fields)
        if donor is not None:
            actual = donor[src:src+len(value)]
            _check(actual == value, 'G9P calibration mismatch')
            value = actual
        data[dst:dst+len(value)] = value


def _firmware(fw):
    """Thumb offsets include the odd-length prefix in __const."""
    def emit(pos, *halfwords):
        struct.pack_into('<%dH' % len(halfwords), fw, pos, *halfwords)

    # Return zero for the absent second bank in both read paths.
    for start in (0x39fd, 0xde87):
        for delta, reg in ((0, 2), (8, 1), (18, 2), (22, 1)):
            emit(start+delta, 0x2000 | reg << 8)  # MOVS Rd,#0
    emit(0x6171, 0xbf00)  # use fall-through configuration
    # Collapse both status words to +1c and both sample pairs to +94/+98.
    for pos in (0x6c3d, 0x6c47, 0x6c49, 0x6c51, 0x6d1d, 0x6d2d):
        old, = struct.unpack_from('<H', fw, pos)
        emit(pos, (old & ~0x7c0) | (7 << 6))
    for start in (0x6c67, 0x6c87):
        for delta, reg, field in ((0, 10, 0x94), (4, 11, 0x98),
                                  (8, 6, 0x94), (16, 8, 0x98)):
            emit(start+delta, 0xf8d0, reg << 12 | field)  # LDR.W Rt,[r0,#field]
    emit(0x76e3, 0xf000, 0xb850)  # B.W +0x7787, skip extra bank setup
    for pos in (0xb3d3, 0xb429):
        emit(pos, *([0xbf00]*6))  # drop candidates 4/5 from minimum selection
    emit(0xbc27, 0x2501, 0xe006)  # MOVS r5,#1 / B +0xbc39 (single-bank path)

    # Upper six lanes: suppress register writes including associated
    # strobes, retaining the original instruction widths and loop
    # structure. Also remove the paired read/modify/write accesses.
    narrow = (
        0xc497, 0xc49d, 0xc4a1, 0xc4a3, 0xc4a9, 0xc4ad, 0xc4af, 0xc4b5,
        0xc4b9, 0xc4bb, 0xc4c1, 0xc4c5, 0xc4c7, 0xc4cd, 0xc4cf, 0xc4d7,
        0xc4dd, 0xc4df, 0xcabf, 0xcac3, 0xcad1, 0xcad5, 0xcae3, 0xcae7,
        0xcaf5, 0xcaf9, 0xcb07, 0xcb09, 0xcb19, 0xcb1f, 0xcb89, 0xcb8f,
        0xd5f5, 0xd609, 0xd627, 0xd639, 0xd64f, 0xd669, 0xd6ff, 0xd713,
        0xd725, 0xd739, 0xd74b, 0xd761, 0xd807, 0xd80d, 0xdbbf, 0xdbc1,
        0xdbd1, 0xdbdf, 0xdbe1, 0xdbf1, 0xdbff, 0xdc01, 0xdc11, 0xdc1f,
        0xdc21, 0xdc31, 0xdc3f, 0xdc41, 0xdc51, 0xdc5f, 0xdc61, 0xdc7b,
        0xdcc3, 0xdcc9)
    wide = (
        0xcab3, 0xcac5, 0xcad7, 0xcae9, 0xcafb, 0xcb15, 0xd4d7, 0xd4e9,
        0xd4ed, 0xd5eb, 0xd5f1, 0xd5ff, 0xd605, 0xd61b, 0xd623, 0xd631,
        0xd635, 0xd643, 0xd64b, 0xd659, 0xd65d, 0xd6ed, 0xd6f9, 0xd701,
        0xd70d, 0xd715, 0xd721, 0xd727, 0xd733, 0xd73b, 0xd747, 0xd74d,
        0xd75d, 0xda4d, 0xda5d, 0xda61, 0xdbb3, 0xdbcb, 0xdbd3, 0xdbeb,
        0xdbf3, 0xdc0b, 0xdc13, 0xdc2b, 0xdc33, 0xdc4b, 0xdc53, 0xdc6f)
    for pos in narrow:
        emit(pos, 0xbf00)  # NOP
    for pos in wide:
        emit(pos, 0xf3af, 0x8000)  # NOP.W
    emit(0x16c71, 0xe052)  # B +0x16d19, omit second-bank block
    emit(0x17111, 0x4770)  # BX LR, omit second-bank routine
    emit(0x1cbef, 0x2a06)  # CMP r2,#6, lane loop bound


def patch_agx_g9g_to_g9p(out: bytearray, base, donor_18=None) -> dict:
    _pin(base, _TV)
    donor = None
    if donor_18 is not None:
        _pin(donor_18, _IPAD)
        donor = _section(donor_18, 'com.apple.AGXG9P', '__const')[1]
    regions = []

    def edit(bid, name):
        va, original = _section(base, bid, name)
        data = bytearray(original)
        regions.append((va, data))
        return data

    count = _gpu_code(edit(_G, '__text'))
    _gpu_tables(edit(_G, '__const'), donor)
    names = edit(_G, '__cstring')
    for old, new in ((b'AGXA10XDevice', b'AGXA10Device'),
                     (b'AGXMetalStatisticsExternalA10X', b'AGXMetalStatisticsExternalA10'),
                     (b'AGXG9G_A0', b'AGXG9P_B0')):
        p = names.index(old + b'\0')
        names[p:p+len(old)] = new.ljust(len(old), b'\0')
    host = edit(_F, '__text')
    for off in (0xcc, 0x12c, 0x174, 0x1c0, 0x20c, 0x258, 0x2a0):
        _check(_word(host, off) == 0x7100051f, 'RTBuddy CMP w8,#1')
        _put(host, off, 0x7100011f | 3 << 10)  # select G9P variant 3
    _firmware(edit(_F, '__const'))
    changes = [sum(x != y for x, y in zip(data, base.b[base.offset(va):base.offset(va)+len(data)]))
               for va, data in regions]
    _check(changes[1:3] == [51, 10], 'G9P data sizes')
    _commit(out, base, regions)
    return {'instructions': count, 'const_bytes': changes[1], 'string_bytes': changes[2],
            'rtbuddy_instructions': 7, 'firmware_bytes': changes[4]}


def _translator(start, entry):
    """Encode a version adapter from the supplied 17.7 ABI listing.

    x2 points at the request, w1 selects the operation. Preserve the caller's
    frame, dispatch through the original function once and only unpack a
    successful reply. No SEP return code is converted to success.
    """
    words = []
    labels = {}
    fixups = []

    def emit(*values):
        words.extend(values)

    def label(name):
        labels[name] = len(words)

    def jump(name, opcode=0x14000000, bits=26):
        fixups.append((len(words), name, opcode, bits))
        emit(0)

    def compare(reg, imm):
        emit(0x7100001f | imm << 10 | reg << 5)

    def cond(name, cc=0):
        jump(name, 0x54000000 | cc, 19)

    # Save x19..x22, fp/lr. x19 holds the request, w20 the reply layout.
    emit(0xa9bd53f3, 0xa9015bf5, 0xa9027bfd, 0x910083fd,
         0xaa0203f3, _mov(20, 0))
    jump('call', 0xb4000002, 19)  # CBZ x2
    emit(_mem(8, 2, 0x50, load=True))
    jump('call', 0x34000008, 19)  # CBZ w8
    for op, dest in ((1, 'one'), (2, 'two'), (4, 'four'), (7, 'seven'),
                     (30, 'legacy'), (44, 'fortyfour'), (65, 'legacy')):
        compare(1, op)
        cond(dest)
    jump('call')

    label('one')
    compare(8, 3)
    cond('call', 3)  # LO: versions 1/2 already fit
    emit(0x2a0803f4, _mov(9, 2), _mem(9, 2, 0x50))  # save version, send v2
    jump('call')
    label('two')
    emit(_mem(9, 2, 0x70, load=True))
    jump('call', 0x35000009, 19)  # nonempty extended field
    emit(_mem(21, 2, 0x68, 8, True), _mov(20, 12), _mem(31, 2, 0x50))
    jump('call')
    label('four')
    emit(_mov(20, 14), _mem(31, 2, 0x50))
    jump('call')
    label('seven')
    emit(_mem(9, 2, 0xac, load=True))
    jump('compatible', 0x36100009, 14)  # TBZ w9,#2
    emit(_mov(0, 0x2c2), _mov(0, 0xe000, 16, True))  # unsupported flag, bad argument
    jump('return')
    label('compatible')
    compare(8, 3)
    cond('call', 3)
    emit(_mov(9, 2), _mem(9, 2, 0x50))
    jump('call')
    label('fortyfour')
    emit(_mov(20, 54))
    label('legacy')
    emit(_mem(31, 2, 0x50))  # version zero

    label('call')
    jump('original', 0x94000000)
    jump('return', 0x35000000, 19)  # CBNZ w0: propagate original failure
    jump('return', 0x34000014, 19)
    compare(20, 5)
    cond('extended', 8)
    emit(_mem(9, 19, 0x94, load=True))
    compare(20, 4)
    cond('return', 3)
    cond('v5', 8)
    emit(_mem(9, 19, 0xb0))
    jump('return')
    label('v5')
    emit(_mem(9, 19, 0xc4))
    jump('return')
    label('extended')
    compare(20, 12)
    cond('reply2')
    compare(20, 14)
    cond('reply4')
    emit(_mem(9, 19, 0x8c, load=True), _mem(9, 19, 0x98))
    jump('return')
    label('reply2')
    # Move the legacy pair forward 16 bytes, restore saved input.
    emit(_mem(9, 19, 0x68, 8, True), _mem(10, 19, 0x70, load=True),
         _mem(9, 19, 0x78, 8), _mem(10, 19, 0x80),
         _mem(21, 19, 0x68, 8), _mem(31, 19, 0x70))
    jump('return')
    label('reply4')
    emit(_mem(9, 19, 0x74, load=True), _mem(10, 19, 0x78, 8, True),
         _mem(9, 19, 0x80), _mem(10, 19, 0x88, 8))
    label('return')
    emit(0xa9427bfd, 0xa9415bf5, 0xa8c353f3, _RET)
    label('original')
    emit(0xd10143ff)  # replay displaced SUB sp,sp,#0x50
    emit(_branch(start+4*len(words), entry+4))
    for index, name, opcode, bits in fixups:
        displacement = labels[name] - index
        _check(-(1 << (bits-1)) <= displacement < 1 << (bits-1), 'shim branch')
        words[index] = opcode | ((displacement & ((1 << bits)-1)) << (0 if bits == 26 else 5))
    return struct.pack('<%dI' % len(words), *words)


def patch_apple_sep_keystore_17_7_abi(out: bytearray, base) -> dict:
    """Use the alignment gap after __stubs, inside the parent executable map."""
    _pin(base, _TV)
    a, src = _section(base, _S)
    start = a + 0x35e00
    entry = a + 0x3ed4
    shim = _translator(start, entry)
    va, size, _, _, _ = base.parts(_S)['__TEXT_EXEC']
    limit = base.parts('com.apple.driver.AppleSEPHDCPManager')['__TEXT_EXEC'][0]
    parent, _, _, n, p = base.seg['__PLK_TEXT_EXEC']
    _check(parent <= va == a and va+size <= start < start+len(shim) <= limit <= parent+n
           and _word(base.b, p+60) & 4, 'KeyStore executable padding bounds')
    gap = base.b[base.offset(va+size):base.offset(limit)]
    _check(len(gap) == limit-va-size and not any(gap), 'occupied KeyStore tail')
    code = bytearray(src)
    _check(_word(src, 0x3ed4) == 0xd10143ff, 'KeyStore frame')
    _put(code, 0x3ed4, _branch(entry, start))
    _put(code, 0x11ffc, 0x53010503)  # UBFX w3,w8,#1,#1: pass flag bit 1
    _put(code, 0x15668, 0x2f00e400)  # MOVI d0,#0: zero legacy request header
    _check(out[base.offset(va+size):base.offset(limit)] == gap, 'modified KeyStore tail')
    _commit(out, base, [(a, code), (start, shim)])
    return {'instructions': 3, 'shim_bytes': len(shim), 'shim_va': hex(start)}


def apply_all_t8010_kext_patches(out: bytearray, base, donor_18) -> dict:
    """Commit all four kexts together, preserving unrelated caller edits."""
    staged = bytearray(out)
    summary = {
        'pcie': patch_apple_t8011_pcie_to_t8010(staged, base, donor_18),
        'agx': patch_agx_g9g_to_g9p(staged, base, donor_18),
        'keystore': patch_apple_sep_keystore_17_7_abi(staged, base),
    }
    out[:] = staged
    return summary


# Regression digests of our synthesized output. The hardware sections were
# independently checked byte-for-byte, and the shim checked as disassembly.
_EXPECTED = {
    (_PC, '__text'): 'd3bb8e4484dc52339c3c787ef8b977b980ae1fd718e42a7b742db50d007e4f49',
    (_G, '__text'): 'e5cbaa7ae027b316e27e59c98805e5f376d3a2ae227888507fb586732d9b1580',
    (_G, '__const'): 'a3775be28354319276491b7580ff1305ccae0bfd2ee69c3bee6da370e642fc4a',
    (_G, '__cstring'): '5d6037745a70ea0cb25f3fd4f6fa3fbcdb0318836256f3214c5ffe65076dc083',
    (_F, '__text'): '49f9e3d0ed0422c0128e04b7520297c2b31cb0958df965d6b47cad95b772d5bf',
    (_F, '__const'): '1a22c57104e545e63fdd293babf72ed6d5f1c69847349e244bca7a8328740fb8',
    (_S, '__text'): '39fb6ea1ab2eb5dd5471af2b678c02a11f9eb642acfd45f4a67ff3033f08594b',
    (_S, 'shim'): '979d6f2e242d045145c41b749417ca884afd74918e3d31125f94f006c89a44e6',
}


def self_test(base, donor_18) -> dict:
    """Check the pinned builds in memory, raising on any output drift."""
    out = bytearray(base.b)
    result = apply_all_t8010_kext_patches(out, base, donor_18)
    for (bid, name), digest in _EXPECTED.items():
        if name == 'shim':
            va, n = _section(base, bid)[0] + 0x35e00, 352
        else:
            va, original = _section(base, bid, name)
            n = len(original)
        p = base.offset(va)
        _check(hashlib.sha256(out[p:p+n]).hexdigest() == digest, bid + ' ' + name)
        out[p:p+n] = base.b[p:p+n]
    _check(out == base.b, 'unexpected edit outside tested regions')
    result['verified_regions'] = len(_EXPECTED)
    return result

