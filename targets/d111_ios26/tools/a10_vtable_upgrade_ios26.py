"""Offline A10 vtable migration. Inputs must already be relocated, before slide serialization.

The class recipes use zero-based *target* slots. Site profiles describe operand
changes for verified donor text only. No comparison kernel is needed to link.
"""
import hashlib
import struct

import iokit26
from kc26 import PAGE, align, check

DC = '__DATA_CONST'
EX = '__TEXT_EXEC'

# Bundle, provider, parent, old/new parent lengths, child lengths, target
# insertions, old slots to drop, inherited slots to refresh.
_AUDIO = (180, 181, 182, 187, 233)
_SKY = 'AppleBasebandPCISkywalkInterfaceBase'
_NET = ('IOSkywalkFamily', 'IOSkywalkNetworkInterface', 213, 214)
_IIS = ('AppleIISController', 'AppleARMIISController', 199, 200)
_RULES = [
    ('AppleT8010', 'AppleARMPlatform', 'AppleARMIO', 186, 189,
     {'AppleT801xIO': 194, 'AppleT8010IO': 194}, (175, 176, 177), (), ()),
    ('AppleDPDisplay', 'IOAVFamily', 'IOAVDisplayMemory', 170, 172,
     {'AppleDPDisplayComponent': 175}, (170, 171), (), ()),
    ('AppleBasebandPCI', *_NET, {_SKY: 228, 'AppleBasebandPCIPDPSkywalkInterface': 228},
     (182,), (), ()),
    ('AppleBasebandPCI', 'IOSkywalkFamily', 'IOSkywalkPacketBufferPool', 31, 31,
     {'AppleBasebandPCISkywalkPacketBufferPool': 31}, (), (), (5, 10)),
    ('AppleBasebandPCIICEPDP', *_NET, {'AppleBasebandPCIMediaSkywalkInterface': 228},
     (182,), (), ()),
    ('AppleCS35L26Amp', 'AppleEmbeddedAudio', 'AppleCSI2CMultipleAudio', 360, 362,
     {'AppleCS35L25Amp': 372, 'AppleCS35L26Amp': 372}, (187, 233), (), ()),
    ('AppleCS42L71Audio', 'AppleEmbeddedAudio', 'AppleCSSPIv2Audio', 361, 364,
     {'AppleCS42L71Audio': 361}, _AUDIO, (331, 332), ()),
    ('AppleCS42L71Audio', 'AppleCSEmbeddedAudio', 'AppleCSHTDCodecMikey', 283, 285,
     {'AppleCS42L71Mikey': 283}, (205, 206), (), ()),
    ('AppleCS42L71Audio', 'AppleARMIISAudio', 'AppleARMIISAudioDevice', 252, 259,
     {'AppleCSCodecMikeyBusAudio': 252}, (175, 176, 177, 206, 255, 256, 257), (), (210,)),
    ('AppleHIDTransportUART', 'AppleHIDTransport', 'AppleHIDTransportProtocol', 208, 211,
     {'AppleHIDTransportProtocolUART': 210}, (177, 178, 179), (), ()),
    ('AppleHIDTransportUART', 'AppleHIDTransport', 'AppleHIDTransportDevice', 218, 223,
     {'AppleHIDTransportDeviceUART': 228}, (186, 191, 197, 198, 199), (), ()),
    ('AppleHIDTransportUART', 'AppleHIDTransport', 'AppleHIDTransportBootloader', 228, 238,
     {'AppleHIDTransportBootloaderSTMB': 234}, (169, 180, 189, 194, 195, 200, 211, 227, 236, 237), (), ()),
    ('AppleHawkingAudio', 'AppleEmbeddedAudio', 'AppleEmbeddedAudio', 342, 343,
     {'AppleHawkingAudio': 342}, (187,), (), ()),
    ('AppleMAX98723Amp', 'AppleEmbeddedAudio', 'AppleEmbeddedAudio', 342, 343,
     {'AppleMAX98723Amp': 359, 'AppleMAXMultiAmp': 359}, (187,), (), ()),
    ('AppleMaggieARCAudio', 'AppleEmbeddedAudio', 'AppleEmbeddedAudio', 340, 343,
     {'AppleMaggieArcAudio': 366}, _AUDIO, (331, 332), ()),
    ('AppleProxDriver', 'IOHIDFamily', 'IOHIDEventDriver', 219, 220,
     {'AppleProxAbstractHIDEventDriver': 229, 'AppleProxHIDEventDriver': 233,
      'AppleAtlantisProxHIDEventDriver': 231}, (217,), (), ()),
    ('AppleT8011PDMAudio', *_IIS, {'ApplePDMController': 223, 'ApplePDMControllerT8011': 223},
     (198,), (), ()),
    ('AppleT8011PDMAudio', 'AppleARMIISAudio', 'AppleARMIISAudioDevice', 256, 259,
     {'ApplePDMAudio': 268}, (255, 256, 257), (), ()),
    ('AppleVirtualMCA', *_IIS, {'AppleVirtualMCAController': 205}, (198,), (), ()),
]

# Qualcomm (d11ap/d10ap) donor vtable rules for relink_qc_baseband_a10_ios26.py.
# Kept separate from _RULES so Intel d111ap/d101ap builds remain strictly unchanged.
# IOSkywalkNetworkInterface in tvOS 26.6.1 inserts slot 182 (213 -> 214), matching _RULES.
QC_EXTRA_RULES = [
    ('AppleBasebandPCI', *_NET, {_SKY: 228, 'AppleBasebandPCIPDPSkywalkInterface': 228},
     (182,), (), ()),
    ('AppleBasebandPCI', 'IOSkywalkFamily', 'IOSkywalkPacketBufferPool', 31, 31,
     {'AppleBasebandPCISkywalkPacketBufferPool': 31}, (), (), (5, 10)),
    ('AppleBasebandPCIMAVPDP', *_NET, {'AppleBasebandPCIQCTunSkywalkInterface': 228},
     (182,), (), ()),
]

# Old and new secondary dispatch counts, excluding the two header words.
_SECONDARY = {'AppleDPDisplayComponent': (4, 6), 'AppleHIDTransportDeviceUART': (10, 12)}


def estimate_vtable_upgrade_bytes() -> tuple[int, int]:
    size = 0
    for _, _, _, before, after, children, *_ in _RULES:
        for name, count in children.items():
            size += 8 * (2 + count + after - before)
            if name in _SECONDARY:
                size += 8 * (2 + _SECONDARY[name][1])
    return align(size), PAGE


def _branch(pc, dst):
    d = dst - pc
    check(d % 4 == 0 and -(1 << 27) <= d < 1 << 27, 'B out of range')
    return 0x14000000 | ((d >> 2) & 0x3ffffff)


def _page(pc, w):
    imm = (w >> 29 & 3) | (w >> 3 & 0x1ffffc)
    return (pc & -4096) + ((imm - ((imm >> 20) << 21)) << 12)


def _adrp(pc, dst, rd):
    d = (dst >> 12) - (pc >> 12)
    check(-(1 << 20) <= d < 1 << 20, 'ADRP out of range')
    return 0x90000000 | ((d & 3) << 29) | ((d >> 2 & 0x7ffff) << 5) | rd


def _adapter(pc, resume):
    # x2 is IOExternalMethodArguments. Replay the displaced load and
    # compact three overlapping ranges in ascending order. Use caller-save
    # temporaries only. All stores are to the input struct or its size field.
    code = [0xf9401853, 0, 0xb9403848, 0x7100011f | (0x588 << 10), 0]
    for src, dst, size in ((0x35e, 0x35d, 0x31), (0x390, 0x38e, 0x82), (0x422, 0x410, 0x102)):
        code.extend([0x91000269 | src << 10, 0x9100026a | dst << 10,
                     0x5280000b | size << 5, 0x3840152c, 0x3800154c,
                     0x7100056b, 0x54ffffa1])
    code.extend([0x91000269 | 0x512 << 10, 0x7900013f,
                 0x52800008 | 0x514 << 5, 0xb9003848])
    code[1] = 0xb4000013 | (len(code) - 1) << 5
    code[4] = 0x54000001 | (len(code) - 4) << 5
    code.append(_branch(pc + 4 * len(code), resume))
    return struct.pack('<%dI' % len(code), *code)


# SHA-256 of donor __TEXT_EXEC, then operand field (lsb, width), signed
# increment in encoded units, and byte offsets relative to donor text.
_SITES = {
    'AppleBasebandPCI': (
        '6f757bb0f7b8b813da1e8a96bd82f166c513d91072755208d1fce1c652b5492a', (
        (5, 16, 16, (  # mov
            0x18, 0xac, 0xf4, 0x128, 0x234, 0x6a0, 0x16c58, 0x16cd8, 0x189a8,
        )),
        (10, 12, 1, (  # ldr
            0x26c, 0x170a4, 0x170a8, 0x170f8, 0x17140, 0x1740c, 0x17554, 0x17da0, 0x17e18, 0x18350,
            0x18558, 0x18568, 0x185cc, 0x18600, 0x18630, 0x186f0, 0x1897c, 0x18d90, 0x18e00, 0x18e18,
            0x18e58, 0x18e94, 0x18ed4, 0x18ef8,
        )),
        (10, 12, 2, (  # ldr
            0x2b4, 0x2cc, 0x340, 0x348, 0x360, 0x3a0, 0x3d8, 0x3e0, 0x3f8, 0x438,
            0x468, 0x4a4, 0x4ac, 0x4c4, 0x4fc, 0x5f8, 0x600, 0x618, 0x658, 0x16f4c,
            0x17044, 0x17080, 0x17090, 0x170d4, 0x170e4, 0x1711c, 0x1712c, 0x171f0, 0x17210, 0x17220,
            0x1727c, 0x17310, 0x17320, 0x17368, 0x17420, 0x17434, 0x17484, 0x174b8, 0x174cc, 0x1750c,
            0x175d0, 0x175d8, 0x175e0, 0x17650, 0x17658, 0x176d8, 0x176ec, 0x17728, 0x177c8, 0x177d0,
            0x1781c, 0x17844, 0x17a10, 0x17a18, 0x17a60, 0x17a6c, 0x17a88, 0x17b60, 0x17b94, 0x17bdc,
            0x17bf0, 0x17c08, 0x17d14, 0x17d2c, 0x17e64, 0x17e6c, 0x17ed0, 0x17ef4, 0x17f0c, 0x17f14,
            0x17f28, 0x17f44, 0x17f4c, 0x17f60, 0x17f7c, 0x17f84, 0x17f98, 0x17fb4, 0x17fcc, 0x17fe4,
            0x18018, 0x18038, 0x18048, 0x18058, 0x18070, 0x18078, 0x1808c, 0x18094, 0x180a8, 0x180b0,
            0x180c4, 0x180dc, 0x180f4, 0x1810c, 0x18124, 0x1813c, 0x1818c, 0x181bc, 0x181c8, 0x18210,
            0x18218, 0x18230, 0x1824c, 0x18280, 0x18298, 0x182fc, 0x18304, 0x18320, 0x1836c, 0x18380,
            0x1839c, 0x183b4, 0x183d0, 0x183d8, 0x183f0, 0x18454, 0x18470, 0x18494, 0x1849c, 0x184b0,
            0x184c4, 0x184c8, 0x184d8, 0x184dc, 0x184ec, 0x184fc, 0x1850c, 0x185b8, 0x185f0, 0x1865c,
            0x18674, 0x186b8, 0x18770, 0x18784, 0x18868, 0x18878, 0x18880, 0x18888, 0x1889c, 0x188a8,
            0x18dbc, 0x18dd0, 0x1a0a8, 0x1a124, 0x1fa48,
        )),
        (10, 12, 16, (  # ldrb
            0x2e4, 0x32c, 0x498, 0x520, 0x4724, 0x1735c, 0x174ac, 0x17b54, 0x17b88, 0x17bd0,
            0x17eac, 0x1835c, 0x18390, 0x18528, 0x185ac, 0x185e4, 0x18638, 0x18650, 0x187e4, 0x187f0,
        )),
        (10, 12, 4, (  # ldr
            0x4cc, 0x3fc4, 0x16e20, 0x17094, 0x170e8, 0x17130, 0x17438, 0x17470, 0x19eb8, 0x19fe0,
            0x1a070,
        )),
        (10, 12, 16, (  # strb
            0x554, 0x16de4, 0x17610, 0x17d98, 0x17e10, 0x17eb8, 0x185a8, 0x185e0, 0x186e8, 0x18718,
            0x18768,
        )),
        (10, 12, 4, (  # str
            0x16c9c, 0x16d88,
        )),
        (10, 12, 2, (  # str
            0x16d74, 0x16de8, 0x17054, 0x170cc, 0x17114, 0x1715c, 0x171d0, 0x17204, 0x17278, 0x172a4,
            0x172bc, 0x172e0, 0x172e8, 0x17304, 0x1733c, 0x17348, 0x17354, 0x17400, 0x17594, 0x175bc,
            0x175e8, 0x17604, 0x176b4, 0x176e0, 0x178c4, 0x17a4c, 0x17a68, 0x17f08, 0x17f40, 0x17f78,
            0x17fb0, 0x17fc8, 0x17fe0, 0x18024, 0x18034, 0x18044, 0x18054, 0x1806c, 0x180d8, 0x180f0,
            0x18108, 0x18120, 0x18138, 0x18150, 0x181f0, 0x18234, 0x18248, 0x18250, 0x183ec, 0x18460,
            0x184ac, 0x18a30, 0x18a5c, 0x18b3c, 0x18b9c, 0x18bec, 0x18c64, 0x18dc4, 0x18ddc,
        )),
        (10, 12, 16, (  # add
            0x17298, 0x172a0, 0x172a8, 0x172b8, 0x172dc, 0x17574, 0x175a4, 0x1766c, 0x17760, 0x17764,
            0x178c0, 0x17a20, 0x181d0, 0x1832c, 0x18340,
        )),
        (15, 7, 2, (  # stp
            0x1729c,
        )),
        (15, 7, 2, (  # ldp
            0x1741c, 0x17828,
        )),
        (5, 16, 8, (  # mov
            0x189ec, 0x18a90, 0x18ad8, 0x18b0c, 0x18c34, 0x18f5c,
        )),
        (10, 12, 1, (  # str
            0x18cf8, 0x18e14, 0x18e24, 0x18e78, 0x18e80,
        )),
    )),
    'AppleBasebandPCIICEPDP': (
        'cbfdccb63e5c4a94321ab59a10da8974116ff2d6f890328c6be9fca89b72482d', (
        (5, 16, 16, (  # mov
            0x18, 0xac, 0xf4, 0x128, 0x230, 0x7c8, 0x810, 0x10f8,
        )),
        (10, 12, 1, (  # ldr
            0x268, 0x2e4, 0x3c8, 0x191c,
        )),
        (10, 12, 2, (  # ldr
            0x2f4, 0x308, 0x388, 0x3d0, 0x3d4, 0x3e8, 0x41c, 0x420, 0x43c, 0x44c,
            0x450, 0x4ac, 0x4f8, 0x508, 0x50c, 0x584, 0x678, 0x680, 0x694, 0x798,
            0x7b0, 0x820, 0x848, 0x890, 0x898, 0x8a4, 0x8ac, 0x91c, 0x938, 0x9b8,
            0x9cc, 0x9ec, 0xa00, 0xa40, 0xa70, 0xa78, 0xa7c, 0xa88, 0xab8, 0xb4c,
            0xb54, 0xb64, 0xb78, 0xb84, 0xbe4, 0xbf4, 0xc04, 0xcc8, 0xd40, 0xd60,
            0xd8c, 0xd94, 0xdac, 0xe14, 0xe30, 0xe40, 0xe48, 0xe60, 0xe98, 0xf68,
            0x1c78, 0x1ca0, 0x2894, 0x2ff0, 0x3094, 0x3750, 0x3758, 0x3768, 0x377c, 0x3790,
            0x37a0, 0x37ac, 0x3818, 0x386c, 0x38c0, 0x3fe0,
        )),
        (10, 12, 4, (  # ldr
            0x2f8, 0x588, 0x8c0, 0x8d8, 0x960, 0x97c, 0x9dc, 0xa10, 0xa90, 0xb80,
            0xc40, 0xce4, 0xdd0, 0x3784,
        )),
        (10, 12, 2, (  # str
            0x338, 0x690, 0x6a0, 0x8b8, 0x8bc, 0x8d0, 0x8d4, 0x9c8, 0x9d8, 0x9fc,
            0xa0c, 0xc00, 0xce0, 0xe2c, 0xe3c, 0x37b8, 0x3834,
        )),
        (10, 12, 16, (  # strb
            0x438, 0x4f4,
        )),
        (10, 12, 16, (  # ldrb
            0x4d8, 0x528, 0xa68, 0xb40, 0x3744,
        )),
        (10, 12, 16, (  # add
            0x6ac, 0x920, 0x93c, 0x958, 0x974,
        )),
        (10, 12, 4, (  # str
            0x8c8, 0x8e0, 0x968, 0x984, 0x9e4, 0xa18, 0xcec, 0xdd8,
        )),
    )),
    'AppleCS35L26Amp': (
        '23ba419650bff7fd777e1ab8f25b0c589b9ecd132b497f7b691db6147a388fc2', (
        (10, 12, 2, (  # ldr
            0x208, 0x218, 0x2c8, 0x2f0, 0x318, 0x340, 0x480, 0x5b8, 0x5dc, 0xb10,
            0xc58, 0xc94, 0x11c8, 0x16f0, 0x1774, 0x17d0, 0x1b28, 0x25c8, 0x2734, 0x2750,
            0x276c, 0x278c, 0x27ac, 0x27ec, 0x2858, 0x2958, 0x2a10, 0x2b24, 0x2b58, 0x2bbc,
            0x2c24, 0x2c8c, 0x2dd0, 0x2e0c, 0x30e8, 0x30f8, 0x3170, 0x31e8, 0x354c, 0x3570,
            0x3630, 0x369c, 0x36e8, 0x37f4, 0x3b48, 0x3f90, 0x3fe0, 0x4440, 0x44a4, 0x44bc,
            0x4544, 0x47d8, 0x4810, 0x4838, 0x4854, 0x4888, 0x4898, 0x4978, 0x49f4, 0x4a14,
            0x4b04, 0x4b30, 0x4b4c, 0x4bc8, 0x4bec, 0x4c00, 0x4c34, 0x4c4c, 0x4d00, 0x4df8,
            0x4e20, 0x4e48, 0x4e60, 0x4eb4, 0x4ed8, 0x5244, 0x5278, 0x528c, 0x52a8, 0x52c0,
            0x52e0, 0x52fc, 0x534c, 0x551c, 0x5530, 0x579c, 0x57b0, 0x57cc, 0x57e0, 0x57f8,
            0x5828, 0x5858, 0x5870, 0x58a0, 0x5940, 0x5968, 0x5990, 0x59b8, 0x5aa4, 0x5ac4,
            0x5ae4, 0x5b04, 0x5b60, 0x5cb8,
        )),
        (10, 12, 1, (  # ldr
            0x11b0, 0x126c, 0x1afc, 0x1c10, 0x232c, 0x236c, 0x2390, 0x29fc, 0x2cdc, 0x35d8,
            0x35f4, 0x3610, 0x38b4, 0x38dc, 0x3a70, 0x3be8, 0x459c, 0x47b0, 0x5310, 0x5784,
        )),
    )),
    'AppleCS42L71Audio': (
        '3f1c13f1ca09f2dc42b6158bfb3d2d282d92229d5ce5fca602cbf745af94629b', (
        (5, 16, 8, (  # mov
            0x18, 0xa0, 0xe8, 0x118, 0xbcfc,
        )),
        (10, 12, 289, (  # str
            0x1f8,
        )),
        (10, 12, 3, (  # ldr
            0x204, 0x14e0, 0x1538, 0x157c, 0x1598, 0x15c4, 0x15e4, 0x1660, 0x1680, 0x16a0,
            0x1774, 0x1794, 0x17b4, 0x1940, 0x1960, 0x19a0, 0x19c4, 0x1b78, 0x1b98, 0x1bc0,
            0x1bdc, 0x1c00, 0x1c34, 0x1c54, 0x1d24, 0x1d3c, 0x1d54, 0x1d70, 0x1eb8, 0x1ed8,
            0x1ef4, 0x1f18, 0x1f34, 0x1f50, 0x1f70, 0x1f90, 0x1fac, 0x2008, 0x204c, 0x20ac,
            0x20f4, 0x210c, 0x213c, 0x2158, 0x2178, 0x2190, 0x21c0, 0x21e4, 0x2204, 0x2244,
            0x2274, 0x2290, 0x22b0, 0x250c, 0x2588, 0x2628, 0x26a8, 0x26c4, 0x271c, 0x2760,
            0x277c, 0x27b0, 0x28dc, 0x28f4, 0x29cc, 0x29ec, 0x2a80, 0x2bbc, 0x2c6c, 0x2c84,
            0x2ca0, 0x3030, 0x3334, 0x3370, 0x33d0, 0x33f0, 0x3418, 0x3724, 0x3794, 0x37b0,
            0x38d0, 0x3900, 0x3924, 0x3940, 0x3960, 0x399c, 0x39b0, 0x39d4, 0x39ec, 0x3a24,
            0x3a40, 0x3a5c, 0x3ac4, 0x3ae0, 0x3afc, 0x3b20, 0x3b38, 0x3b58, 0x3b8c, 0x3bc4,
            0x3bdc, 0x3bfc, 0x3c18, 0x3c38, 0x3c54, 0x3c70, 0x3c98, 0x3cb4, 0x3cd0, 0x3cf0,
            0x3d10, 0x3d2c, 0x3d4c, 0x3d6c, 0x3d88, 0x3da4, 0x3dc4, 0x3de0, 0x3dfc, 0x3e18,
            0x3e38, 0x3e54, 0x3e70, 0x3e8c, 0x3eb4, 0x3edc, 0x3ef8, 0x3f14, 0x3f30, 0x3f4c,
            0x3f68, 0x3f90, 0x3fac, 0x3fd0, 0x3ff4, 0x4010, 0x4030, 0x4054, 0x4078, 0x4098,
            0x40c0, 0x40fc, 0x411c, 0x414c, 0x4168, 0x4184, 0x41a0, 0x41c8, 0x429c, 0x42bc,
            0x4358, 0x4464, 0x4480, 0x449c, 0x44b8, 0x44f8, 0x4518, 0x4538, 0x4554, 0x4574,
            0x4590, 0x45b0, 0x45cc, 0x45ec, 0x4608, 0x4620, 0x4640, 0x4660, 0x467c, 0x4838,
            0x4854, 0x4878, 0x48e8, 0x4908, 0x4928, 0x4944, 0x4994, 0x49cc, 0x4a04, 0x4b74,
            0x4b9c, 0x4bb8, 0x4bd4, 0x4bf4, 0x4c10, 0x4c58, 0x4d48, 0x4d78, 0x4d98, 0x4dc0,
            0x4e5c, 0x4ec8, 0x4ee0, 0x4efc, 0x536c, 0x5698, 0x56bc, 0x56dc, 0x56fc, 0x5718,
            0x5820, 0x5848, 0x5864, 0x5894, 0x58b0, 0x58cc, 0x5908, 0x5924, 0x5950, 0x5ab4,
            0x5ad4, 0x5bdc, 0x5bf8, 0x5c20, 0x5c38, 0x5c60, 0x5de4, 0x5ed4, 0x5ef8, 0x5f18,
            0x5f38, 0x5f58, 0x5f80, 0x5f9c, 0x5fc0, 0x6014, 0x6030, 0x6064, 0x6094, 0x60c4,
            0x611c, 0x613c, 0x6170, 0x61a4, 0x61f4, 0x6320, 0x635c, 0x6374, 0x63b0, 0x63ec,
            0x640c, 0x6438, 0x6470, 0x6490, 0x64b0, 0x64cc, 0x6518, 0x6aa8, 0x6ad0, 0x6aec,
            0x6b08, 0x6b28, 0x6b44, 0x6b80, 0x6dcc, 0x6de8, 0x7f18, 0x807c, 0x80f4, 0x8160,
            0x82ec, 0x831c, 0x8554, 0x856c, 0x8588, 0x85b8, 0x85d8, 0x85f4, 0x8610, 0x862c,
            0x864c, 0x86d4, 0x86f0, 0x879c, 0x87b8, 0x87d0, 0x87ec, 0x880c, 0x8858, 0x88d0,
            0x88ec, 0x8908, 0x892c, 0x8948, 0x8964, 0x8984, 0x8e68, 0x8f08, 0x9088, 0x90ac,
            0x9168, 0x9224, 0xa948, 0xa964, 0xa98c, 0xa9ac, 0xac98, 0xad60, 0xad90, 0xadb8,
            0xadd4, 0xae08, 0xae50, 0xae64, 0xaebc, 0xaee0, 0xaf10, 0xaf3c, 0xb21c, 0xb22c,
            0xb23c, 0xb24c, 0xb25c, 0xb284, 0xb324, 0xb36c, 0xb384, 0xb440, 0xb464, 0xb494,
            0xb4b8, 0xc31c, 0xc8e8, 0xc918, 0xc950, 0xc970, 0xc990, 0xc9ac, 0xca58, 0xcaa8,
            0xce18, 0xcf10, 0xcf40, 0xd33c, 0xfcf4, 0xfd70, 0xfe04, 0xfe9c, 0xff28, 0xffb4,
            0x10084,
        )),
        (10, 12, 4, (  # ldr
            0x1448, 0x1820, 0x1840, 0x1858, 0x1a48, 0x1aa0, 0x1acc, 0x1dc0, 0x1de8, 0x1e0c,
            0x1e2c, 0x1e9c, 0x1fe4, 0x20d4, 0x2368, 0x287c, 0x2988, 0x2be4, 0x2c40, 0x2dcc,
            0x2f44, 0x2f60, 0x2f7c, 0x2f98, 0x2fb4, 0x2fd0, 0x3560, 0x3578, 0x35a8, 0x35cc,
            0x3610, 0x37d0, 0x38ac, 0x42d4, 0x48d0, 0x4a40, 0x4a54, 0x4c9c, 0x5624, 0x5674,
            0x5750, 0x576c, 0x5788, 0x58e8, 0x5ba4, 0x6390, 0x63cc, 0x658c, 0x6600, 0x6e54,
            0x6e6c, 0x7d48, 0x7e8c, 0x7ecc, 0x7f34, 0x8004, 0x8054, 0x80c8, 0x8134, 0x8474,
            0x8494, 0x8a88, 0x8ab4, 0x8aec, 0x8e00, 0x8e20, 0x8ea0, 0x8ec0, 0xa7d8, 0xa7f4,
            0xb7c0, 0xd70c, 0xf2e0, 0xf800,
        )),
        (10, 12, 5, (  # ldr
            0x186c, 0x1ab8, 0x1d00, 0x3758, 0x4894, 0x48b4, 0x4f48, 0x4fbc, 0x6ef4, 0x7200,
            0x72b4, 0x7324, 0x7360, 0x7e6c, 0x9348, 0x9358, 0x9388, 0x939c, 0x9410, 0x9424,
            0x9974, 0x998c, 0x99e8, 0x9a00, 0x9a68, 0x9be0, 0x9c10, 0x9c2c, 0x9c94, 0x9ca4,
            0x9ccc, 0x9ce0, 0x9d5c, 0x9d70, 0x9ec8, 0x9edc, 0x9f60, 0x9f70, 0x9f98, 0x9fbc,
            0xa034, 0xa04c,
        )),
        (10, 12, 2, (  # ldr
            0x1fd0, 0x49f4, 0x4cc0, 0x6bb8, 0xacfc, 0xaf60, 0xaf88, 0xafbc, 0xafd8, 0xaff0,
            0xb004,
        )),
        (10, 12, 1, (  # ldr
            0x8f90, 0x9144, 0xc140, 0xcd18, 0xd084, 0x104bc,
        )),
        (10, 12, 289, (  # ldr
            0x8fdc, 0x9060, 0x9204,
        )),
        (10, 12, 8, (  # ldrb
            0xbc50,
        )),
        (10, 12, 8, (  # strb
            0xbc5c,
        )),
        (5, 16, 16, (  # mov
            0xd384, 0xf154, 0xf1dc, 0xf224, 0xf254, 0x105a0,
        )),
        (10, 12, 10, (  # ldr
            0xd720, 0xd74c, 0xd7b8, 0xf300, 0xf458, 0xf474, 0xf4c0, 0xf504, 0xf5d0, 0xf5f4,
            0xf614, 0xf670, 0xf6a8, 0xf77c, 0xf7c0, 0xf7d8, 0xf804, 0xf8b4, 0xf8c8, 0xf8e8,
            0xf9b4, 0xf9d4, 0xfaa8, 0xfacc, 0xfbb0, 0xfbb8, 0xfbd0, 0xfbe8, 0xfc08, 0xfc24,
            0xfcc4, 0xfd38, 0xfdcc, 0xfe64, 0xfef0, 0xff7c, 0x10050, 0x10094, 0x100d0, 0x100fc,
            0x1011c, 0x10194, 0x101b4, 0x10218, 0x1022c, 0x10240, 0x1025c, 0x1029c, 0x102b4, 0x102c8,
            0x102e4, 0x10304, 0x1031c, 0x10390, 0x103b0, 0x103e4, 0x10468, 0x10494, 0x104cc,
        )),
        (10, 12, 10, (  # str
            0xf314, 0xf404, 0xf694, 0xf7f0, 0xf8dc, 0xfbe4,
        )),
    )),
    'AppleDPDisplay': (
        '8491dc25bc38735eaed4086d2e3c520b1a20ef6a000e1ab92ab7900e902621fc', (
        (10, 12, 16, (  # add
            0xa19c, 0xa1c8, 0xa2e4, 0xa344, 0xa394, 0xa550,
        )),
    )),
    'AppleHIDTransportUART': (
        'd449ddb5f89ee3060828497b25e725ba2aa492652f4d65e48e1c4186acd2f428', (
        (5, 16, 8, (  # mov
            0x18, 0xa0, 0xe8, 0x118, 0x393c,
        )),
        (10, 12, 24, (  # ldr
            0x2f0, 0xb7c, 0xb98, 0xcf0, 0xe34, 0x105c, 0x1580, 0x15b4, 0x20f4, 0x2380,
            0x2668, 0x2758, 0x299c, 0x29b0, 0x3774,
        )),
        (10, 12, 24, (  # str
            0x808, 0xd04,
        )),
        (10, 12, 3, (  # ldr
            0xf5c, 0x1884, 0x1c34, 0x1db0, 0x25ac, 0x2aac,
        )),
        (10, 12, 5, (  # ldr
            0x10ac, 0x1648, 0x2678, 0x29a4, 0x29b8, 0x31a0, 0x3780, 0x6940, 0x6d6c, 0x7454,
            0x7468, 0x7f90, 0x8344, 0xb9b0, 0xbbbc, 0xbf80, 0xe120, 0xe200,
        )),
        (5, 16, 16, (  # mov
            0x478c, 0x4824, 0x486c, 0x489c, 0xabb0,
        )),
        (10, 12, 40, (  # add
            0x47c4, 0x47ec, 0x48c4, 0x4920, 0x496c,
        )),
        (10, 12, 1, (  # str
            0x47c8, 0x47f0, 0x48c8, 0x4924, 0x4970,
        )),
        (10, 12, 34, (  # str
            0x4e94, 0x65d8,
        )),
        (10, 12, 34, (  # ldr
            0x65c4, 0x6968, 0x69d4, 0x6cd0, 0x6d40, 0x722c, 0x728c, 0x7344, 0x73a0, 0xa4e4,
        )),
        (10, 12, 68, (  # ldr
            0x683c, 0x7810,
        )),
        (10, 12, 68, (  # str
            0x6938, 0x6d64,
        )),
        (10, 12, 1, (  # ldr
            0x6bac, 0x6bc0, 0x6bd0, 0xe670,
        )),
        (10, 12, 16, (  # ldrb
            0xaa7c,
        )),
        (10, 12, 2, (  # ldr
            0xaa90, 0xaab8, 0xaaf0, 0xaafc, 0xab4c, 0xab74, 0xc3b0, 0xc718, 0xdb84,
        )),
        (10, 12, 8, (  # sub
            0xab24,
        )),
        (12, 9, -8, (  # ldr
            0xab2c, 0xab48, 0xab70,
        )),
        (10, 12, 8, (  # add
            0xab54, 0xab7c,
        )),
        (5, 16, 32, (  # mov
            0xb4a8, 0xb530, 0xb578, 0xb5a8, 0xe6a0,
        )),
        (10, 12, 5, (  # str
            0xb6b8,
        )),
        (15, 7, 10, (  # stp
            0xb6c4,
        )),
        (10, 12, 10, (  # ldr
            0xb7ec, 0xb9a0, 0xbbac, 0xbd60, 0xbd70, 0xbdb4, 0xbdc0, 0xbf70, 0xbf78, 0xbf90,
            0xbfac, 0xbfc0, 0xc224, 0xc23c, 0xc250, 0xc4ec, 0xcb54, 0xcbec, 0xcc30, 0xcc44,
            0xcdb0, 0xd884, 0xd8c0, 0xd9a8, 0xd9c4, 0xd9ec, 0xda04, 0xda14, 0xdd84, 0xdfac,
            0xe0b4, 0xe118, 0xe128, 0xe19c, 0xe1f8, 0xe208, 0xe218,
        )),
        (10, 12, 20, (  # ldr
            0xb7f4, 0xc8ac, 0xdd80,
        )),
        (10, 12, 10, (  # str
            0xb814, 0xb850, 0xbd6c, 0xbd84,
        )),
        (10, 12, 80, (  # add
            0xd2d0, 0xd2e0, 0xd2f8,
        )),
        (10, 12, 8, (  # ldr
            0xd4a4,
        )),
    )),
    'AppleHawkingAudio': (
        '830d31ebf390b511fcc0050446f1f4d17279a37beaf59ce8a6eca4da79bd9c40', (
        (10, 12, 1, (  # ldr
            0x22c, 0x480,
        )),
    )),
    'AppleMAX98723Amp': (
        '79525cafac3089663bbe153b86e5834565fcbd1e960f836d0bbfdb8c0b92a8c7', (
        (10, 12, 1, (  # ldr
            0x280, 0x29c, 0x2b8, 0x314, 0x330, 0x34c, 0x438, 0x464, 0x47c, 0x608,
            0x6e8, 0x710, 0x754, 0x7b4, 0x7d0, 0x7f4, 0x840, 0x854, 0x9f8, 0xa1c,
            0xa40, 0xa64, 0xa88, 0xaac, 0xb9c, 0xda0, 0xe1c, 0xe4c, 0xe70, 0xea0,
            0xec0, 0xf00, 0xf1c, 0xf38, 0xf54, 0x1000, 0x1094, 0x10e8, 0x16cc, 0x16e8,
            0x17dc, 0x1a8c, 0x1b54, 0x1b7c, 0x1bb0, 0x1c04, 0x1cec, 0x1d04, 0x1ea4, 0x1eb8,
            0x1f7c, 0x1f90, 0x1fa4, 0x1fbc, 0x201c, 0x204c, 0x2068, 0x2124, 0x2134, 0x2144,
            0x215c, 0x21a4, 0x21bc, 0x2234, 0x2264, 0x238c, 0x24f4, 0x267c, 0x2698, 0x26cc,
            0x270c, 0x2b30, 0x2bc4, 0x2be4, 0x2c50, 0x2e4c, 0x30c8,
        )),
    )),
    'AppleMaggieARCAudio': (
        'c96f0b765840e3f14c6b9451506ccf2a90acd7d3034b1ad8b7e565b87167329b', (
        (10, 12, 3, (  # ldr
            0x33c, 0x8b0, 0xd38, 0xd48, 0x1594, 0x15ac, 0x15c4, 0x15dc, 0x16b8, 0x1e70,
            0x1efc, 0x1f10, 0x1f30, 0x21c4, 0x25d0, 0x2694, 0x2990, 0x2a48, 0x2ba0, 0x2bb8,
            0x2cdc, 0x2e18, 0x2ef4, 0x2fc4, 0x3108, 0x33e0, 0x35a0, 0x35bc, 0x35d0, 0x35e8,
            0x3600, 0x3618, 0x3630, 0x3648, 0x3660, 0x3678, 0x369c, 0x36b8, 0x36d4, 0x36ec,
            0x3704, 0x371c, 0x37bc, 0x391c, 0x3940, 0x3a14, 0x3aa0, 0x3ab8, 0x3b1c, 0x3b3c,
            0x3c0c, 0x3d60, 0x3e24, 0x3e48, 0x3e60, 0x3e78, 0x3e90, 0x3ebc, 0x3ecc, 0x3ef4,
            0x3f08, 0x3f64, 0x3f78, 0x3fa0, 0x3fb8, 0x3fe4, 0x3ff4, 0x401c, 0x4030, 0x4090,
            0x40a4, 0x40cc, 0x418c, 0x41a8, 0x41c0, 0x41e0, 0x4200, 0x4214, 0x4234, 0x4250,
            0x430c, 0x4330, 0x4a98, 0x4ab0, 0x4acc, 0x4ae4, 0x4b4c, 0x4b60, 0x4d6c, 0x4d98,
            0x4db8, 0x4dd8, 0x4df8, 0x4e18, 0x4e38, 0x4e58, 0x4e78, 0x4e98, 0x4eb8, 0x4edc,
            0x4ef4, 0x4f0c, 0x4f24, 0x4f3c, 0x4f58, 0x4f74, 0x4f90, 0x4fac, 0x4fc8, 0x4fe4,
            0x5000, 0x501c, 0x5038, 0x5070, 0x5090, 0x50ac, 0x50d8, 0x50f4, 0x5118, 0x5170,
            0x5198, 0x5490, 0x54fc, 0x5520, 0x574c, 0x57b8, 0x57f8, 0x58e8, 0x5930, 0x595c,
            0x59c8, 0x59dc, 0x5a0c, 0x5a30, 0x5a60, 0x5abc, 0x5b04, 0x5b24, 0x5c50,
        )),
        (5, 16, 8, (  # mov
            0x1368, 0x13f0, 0x1438, 0x1468, 0x6258,
        )),
        (10, 12, 22, (  # str
            0x15f4,
        )),
        (10, 12, 22, (  # ldr
            0x1ef0, 0x21d8, 0x2688, 0x2a3c, 0x3594, 0x37b0, 0x3910, 0x3a08, 0x3a94, 0x3b30,
            0x3c00, 0x3d54, 0x3e3c, 0x4244, 0x4a8c, 0x510c, 0x5640, 0x5718, 0x57ac, 0x5950,
            0x59bc, 0x5a24, 0x5ab0, 0x5c44,
        )),
        (10, 12, 5, (  # ldr
            0x2660, 0x2b64, 0x2ecc, 0x2f9c, 0x3360, 0x33c8,
        )),
        (10, 12, 4, (  # ldr
            0x3044,
        )),
        (5, 16, 3, (  # mov
            0x5188, 0x51b0,
        )),
    )),
    'AppleProxDriver': (
        '1903cf57b62bfb90fc38d904f6549831fae6ef6e59eb148b3d3173c56c0a57f6', (
        (10, 12, 1, (  # ldr
            0x380, 0x480, 0x584, 0x604, 0x660, 0x730, 0x834, 0xe88, 0xe98, 0xeb0,
            0x1408, 0x1458, 0x14d0, 0x15b0, 0x1710, 0x17e4, 0x1814, 0x18cc, 0x190c, 0x19b8,
            0x1a58, 0x1bf8, 0x1cc0, 0x1d78, 0x1e1c, 0x1fe4, 0x41c8, 0x42b4, 0x4354, 0x4440,
            0x45e4, 0x46cc, 0x4790, 0x4870, 0x48d8, 0x49d8, 0x4a88, 0x4bf8, 0x4d78, 0x4e08,
        )),
    )),
    'AppleT8010': (
        '4babf91f5a4eea92e762985636f2a4aca28f239274abf3655c3f98179b60b171', (
        (10, 12, 3, (  # ldr
            0x240, 0x258, 0x284, 0x2b8, 0x2d4, 0x310, 0x340, 0x3dc, 0x464, 0x574,
            0x65c, 0x7c8, 0x854, 0x884, 0x894, 0x938, 0x948, 0xa00, 0xa18, 0xa2c,
            0xa7c, 0xcb0, 0xcd8, 0x127c,
        )),
    )),
    'AppleT8011PDMAudio': (
        'e98eda294a83fe5d7caa6820163d163318ed50904d167c89e75d38da32164990', (
        (10, 12, 1, (  # ldr
            0x438, 0x44c, 0x5ec, 0xa58, 0xa68, 0x1314, 0x132c, 0x139c, 0x182c, 0x1844,
            0x18f8, 0x1c14, 0x1c40, 0x20a8, 0x2194, 0x2504, 0x25f4, 0x26e4, 0x27fc, 0x2a00,
            0x2b60, 0x2d9c, 0x2dac, 0x2ef4, 0x32c0, 0x3314, 0x3378, 0x3410, 0x34b4, 0x35d4,
            0x3610, 0x3858, 0x38d0, 0x3e2c, 0x3e3c, 0x3e70, 0x4080, 0x430c, 0x4314, 0x440c,
            0x4414, 0x448c, 0x4494, 0x44e8, 0x44f0, 0x4500, 0x4508, 0x46f4, 0x46fc, 0x4718,
            0x4720, 0x49b8, 0x4a64, 0x4a6c, 0x4af0, 0x4af8, 0x4be0, 0x4c74, 0x4c7c, 0x67c4,
            0x682c, 0x687c,
        )),
        (10, 12, 3, (  # ldr
            0xab4, 0x2024, 0x26d0, 0x2ee4, 0x3e50, 0x3ef8, 0x3fe0, 0x4194, 0x4268, 0x4278,
            0x42bc, 0x4524, 0x47d4, 0x4d58, 0x4df0,
        )),
        (5, 16, 8, (  # mov
            0x12e8, 0x3bc0, 0x3c48, 0x3c90, 0x3cc0, 0x4ea0,
        )),
        (10, 12, 1, (  # str
            0x3e18, 0x3e28, 0x3ef0,
        )),
    )),
    'AppleUSBCardReader': (
        'd5ca133746fdfcdf7b52b72d26d6244148f53b0e46aa36b7161ef36e58c791c0', (
        (10, 12, 1, (  # ldr
            0x758, 0xbac,
        )),
    )),
    'AppleVirtualMCA': (
        '2948490d16e971560d40d0b473c8e98dd7f555a2e6e870d93ee88a48b3e0c51c', (
        (10, 12, 1, (  # ldr
            0xa58, 0xd54, 0xd6c, 0x138c, 0x1f20, 0x22d8, 0x2a4c, 0x2bd0, 0x3620, 0x36a8,
            0x38bc, 0x399c, 0x3c28, 0x3d54, 0x3e24, 0x3f54, 0x40e4, 0x415c, 0x459c, 0x4784,
            0x49cc,
        )),
    )),
    'IOMobileGraphicsFamily': (
        '2101afbaa617963091a669f381a183dead5cd4d3ad38f9ee86f346e87f4f16bf', (
    )),
    'IOUSBMassStorageDriver': (
        '7755198cac3dd413ec5197be780c1ce6545e25bf8ab26091d18208ffecfc725f', (
        (10, 12, 1, (  # ldr
            0xabe8, 0x13b94,
        )),
    )),
}

def _references(words, pc, moves):
    """Find page materializations followed by ADD, including split pairs."""
    for i, w in enumerate(words):
        if w & 0x9f000000 != 0x90000000:
            continue
        page = _page(pc + 4*i, w)
        rd = w & 31
        for j in range(i+1, min(len(words), i+12)):
            x = words[j]
            if x & 0xffc003e0 == 0x91000000 | (rd << 5):
                old = page + (x >> 10 & 4095)
                if old in moves:
                    yield i, j, old
            if x & 31 == rd or x & 0x7c000000 == 0x14000000 or x == 0xd65f03c0:
                break


def apply_vtable_upgrades(out: bytearray, extra: bytearray, extra_vm: int, plan: dict,
                          caches, slides: set, vtable_pool_vm: int, vtable_pool_size: int,
                          shim_exec_vm: int, shim_exec_size: int) -> dict:
    """Validate and stage all edits before committing to the caller's buffers."""
    base = caches['tvos26']
    entries = {o['bundle_id'].split('.')[-1]: o for o in plan['kexts'] if o['segments']}
    objects = {k.split('.')[-1]: k for k in base.info}
    staging = plan['staging']
    check(extra_vm == plan['extra_vm'], 'staging origin mismatch')
    check(_SITES.keys() <= entries.keys(), 'incomplete A10 graft set')
    pools = [(vtable_pool_vm, vtable_pool_size, '__EXT_DATA_CONST', 1),
             (shim_exec_vm, shim_exec_size, '__EXT_TEXT_EXEC', 5)]
    protected = [(p[2], p[1]) for o in entries.values() for p in o['segments'].values()]
    for k in ('exec_vm', 'const_vm'):
        protected.append((plan.get('button', {}).get(k, 0), PAGE))
    sb = plan.get('sandbox_blobs', {})
    for k in ('sb1', 'sb2'):
        protected.append((sb.get(k+'_vm', 0), sb.get(k+'_size', 0)))
    for (vm, size, seg, prot), need in zip(pools, estimate_vtable_upgrade_bytes()):
        start, length, flags = staging[seg]
        check(flags == prot and start <= vm and vm+size <= start+length, seg+' bounds/protection')
        check(vm % PAGE == size % PAGE == 0 and size >= need, seg+' pool alignment/size')
        check(extra_vm <= vm and vm+size <= extra_vm+len(extra), seg+' outside extra')
        check(all(a+n <= vm or vm+size <= a for a, n in protected if n), seg+' pool overlap')
        check(not any(extra[vm-extra_vm:vm-extra_vm+size]) and
              not any(vm <= s < vm+size for s in slides), seg+' pool occupied')
    check(all(not (p & 2 and p & 4) for _, _, p in staging.values()), 'W+X staging')
    code = [(v, v+n) for k, (v, n, *_) in base.seg.items() if 'TEXT_EXEC' in k]
    code.extend((o['segments'][EX][2], o['segments'][EX][2]+o['segments'][EX][1])
                for o in entries.values() if EX in o['segments'])

    def read(va, count):
        buf, pos = (extra, va-extra_vm) if extra_vm <= va < extra_vm+len(extra) else (out, base.offset(va))
        return list(struct.unpack_from('<%dQ' % count, buf, pos))

    check(vtable_pool_vm+vtable_pool_size <= shim_exec_vm or
          shim_exec_vm+shim_exec_size <= vtable_pool_vm, 'pool alias')
    tables = {}
    donor_parents = {}
    edits = {}
    retired, added = set(), set()
    moves, stats = {}, {}
    # Group cache access by tag. CachePool retains only one non-base donor.
    needed = set(_SITES) | {r[1] for r in _RULES} | {'IOHIDFamily'}
    def tag(k):
        return entries[k]['donor'] if k in entries else 'tvos26'

    for key in sorted(needed, key=tag):
        obj = entries.get(key)
        d = caches[tag(key)]
        bid = obj['bundle_id'] if obj else objects[key]
        classes = iokit26.classes(d, bid)
        shift = 0
        if obj:
            dc = obj['segments'][DC]
            check(dc[0] == d.parts(bid)[DC][0], bid+' donor data mismatch')
            shift = dc[2]-dc[0]
        tables[key] = {cn: (v+shift, len(s)) for cn, (_, v, s) in classes.items()}
        if key not in _SITES:
            continue
        a, _, pc, n = obj['segments'][EX]
        off = d.offset(a)
        for child, provider, parent, before, *_ in _RULES:
            if child != key:
                continue
            parent_id = entries[provider]['bundle_id'] if provider in entries else objects[provider]
            pair = (tag(key), parent_id)
            if pair not in donor_parents:
                donor_parents[pair] = iokit26.classes(d, parent_id)
            check(len(donor_parents[pair][parent][2]) == before, parent+' donor ABI mismatch')
        digest, fields = _SITES[key]
        check(hashlib.sha256(d.b[off:off+n]).hexdigest() == digest, bid+' unsupported text')
        total = 0
        for bit, width, delta, sites in fields:
            for r in sites:
                w, = struct.unpack_from('<I', extra, pc+r-extra_vm)
                check(w == struct.unpack_from('<I', d.b, off+r)[0], bid+' changed site '+hex(r))
                mask = (1 << width)-1
                value = (w >> bit & mask)+delta
                check(0 <= value <= mask, 'ABI immediate overflow')
                edits[pc+r] = struct.pack('<I', (w & ~(mask << bit)) | (value << bit))
                total += 1
        stats[key] = dict(operands=total, tables={})

    def instruction(key, r, expected, word):
        va = entries[key]['segments'][EX][2]+r
        check(struct.unpack_from('<I', extra, va-extra_vm)[0] == expected, key+' hook mismatch')
        edits[va] = struct.pack('<I', word)

    # UART's first SIMD pair becomes a single unscaled store at +0xe8.
    instruction('AppleHIDTransportUART', 0x224, 0xad070260, 0x3c800260 | 0xe8 << 12)
    graphics = 'IOMobileGraphicsFamily'
    hook = entries[graphics]['segments'][EX][2]+0x5d20
    instruction(graphics, 0x5d20, 0xf9401853, _branch(hook, shim_exec_vm))
    edits[shim_exec_vm] = _adapter(shim_exec_vm, hook+4)
    # Match IOExternalMethodDispatch.checkStructureInputSize (0x514 -> 0x588) so
    # IOUserClient::externalMethod lets iOS 26 0x588-byte swap structs reach _adapter.
    iomfb_chk_va = entries[graphics]['segments'][DC][2] + 0x1894
    check(struct.unpack_from('<I', extra, iomfb_chk_va - extra_vm)[0] == 0x514,
          'IOMobileGraphicsFamily checkStructureInputSize mismatch')
    edits[iomfb_chk_va] = struct.pack('<I', 0x588)

    # Bump kalloc_type_view kt_size (flags=0x61) for expanded grafted kext classes
    # (prevents under-allocation / timeouts in Audio, MaggieARC haptics, Baseband, HID UART).
    _KALLOC_BUMPS = (
        ('AppleBasebandPCI',       0x8ad8, 0x230, 0x240),
        ('AppleBasebandPCI',       0x9bd8, 0x228, 0x238),
        ('AppleBasebandPCI',       0x9f58, 0x0d8, 0x0e0),
        ('AppleBasebandPCIICEPDP', 0x1928, 0x288, 0x298),
        ('AppleCS42L71Audio',      0x4e78, 0xc40, 0xc48),
        ('AppleCS42L71Audio',      0x5038, 0x288, 0x298),
        ('AppleHIDTransportUART',  0x1b08, 0x1a0, 0x1a8),
        ('AppleHIDTransportUART',  0x1b48, 0x208, 0x218),
        ('AppleHIDTransportUART',  0x1b88, 0x170, 0x190),
        ('AppleMaggieARCAudio',    0x1c08, 0x268, 0x270),
        ('AppleT8011PDMAudio',     0x2fc0, 0x258, 0x260),
    )
    for kname, dc_off, old_sz, new_sz in _KALLOC_BUMPS:
        if kname not in entries:
            continue
        kva = entries[kname]['segments'][DC][2] + dc_off
        old_q = (old_sz << 32) | 0x61
        new_q = (new_sz << 32) | 0x61
        actual_q, = struct.unpack_from('<Q', extra, kva - extra_vm)
        check(actual_q == old_q, f'{kname} kalloc_type_view mismatch at +{dc_off:#x}: {actual_q:#x}')
        edits[kva] = struct.pack('<Q', new_q)

    cursor = vtable_pool_vm
    for key, provider, parent, before, after, children, insert, drop, refresh in _RULES:
        pv, pn = tables[provider][parent]
        check(pn == after and after-before == len(insert)-len(drop), parent+' layout')
        inherited = read(pv, pn)
        for name, count in children.items():
            old, actual = tables[key][name]
            check(actual == count and read(old-16, 2) == [0, 0], name+' old header/length')
            start, size = entries[key]['segments'][DC][2], entries[key]['segments'][DC][1]
            tail_words = _SECONDARY[name][0]+2 if name in _SECONDARY else 0
            check(start <= old-16 and old+8*(count+tail_words) <= start+size,
                  name+' outside donor constants')
            source = read(old, count)
            slots = [x for i, x in enumerate(source) if i not in drop]
            for i in insert:
                slots.insert(i, inherited[i])
            for i in refresh:
                slots[i] = inherited[i]
            if name == 'AppleCS42L71Mikey':
                slots[77] = read(tables['IOHIDFamily']['IOHIDDevice'][0]+77*8, 1)[0]
            new = cursor+16
            moves[old-16], moves[old] = cursor, new
            primary = len(slots)
            if name in _SECONDARY:
                m, n = _SECONDARY[name]
                sub = old+count*8
                tail = read(sub, m+2)
                target = read(pv+pn*8, n+2)
                check(tail[1] == target[1] == 0 and target[0] > (1 << 64)-4096, name+' secondary')
                if m == 4:
                    tail.extend(target[6:8])
                else:
                    tail[0] = target[0]
                    tail.insert(9, target[9])
                    # The UART ABI uses the primary adjusted dispatch entry here.
                    tail[10] = inherited[185]
                    tail.insert(11, target[11])
                moves[sub+16] = new+primary*8+16
                slots.extend(tail)
                count += m+2
            for i, ptr in enumerate(slots):
                if i in (primary, primary+1):
                    continue  # offset-to-top and null RTTI are not pointers
                check(ptr % 4 == 0 and any(lo <= ptr < hi for lo, hi in code),
                      name+' invalid function '+hex(ptr))
                added.add(new+i*8)
            retired.update(range(old-16, old+count*8, 8))
            edits[old-16] = bytes(16+count*8)
            edits[cursor] = struct.pack('<%dQ' % (len(slots)+2), 0, 0, *slots)
            stats[key]['tables'][name] = dict(old=old, new=new, slots=len(slots), old_words=count)
            cursor = new+len(slots)*8
    check(cursor <= vtable_pool_vm+vtable_pool_size, 'vtable overflow')

    pairs = []
    for obj in entries.values():
        if EX not in obj['segments']:
            continue
        _, _, pc, n = obj['segments'][EX]
        words = struct.unpack_from('<%dI' % (n//4), extra, pc-extra_vm)
        for i, j, old in _references(words, pc, moves):
            dst = moves[old]
            va = pc+i*4
            enc = struct.pack('<I', _adrp(va, dst, words[i] & 31))
            check(edits.setdefault(va, enc) == enc, 'shared ADRP page conflict')
            check(pc+j*4 not in edits, 'ADD conflict')
            edits[pc+j*4] = struct.pack('<I', words[j] & ~(4095 << 10) | (dst & 4095) << 10)
            pairs.append((va, pc+j*4, dst))
    # The verified builds materialize at least one address for every table.
    check(len(pairs) == 144, 'unexpected A10 materialization count')
    referenced = {dst for _, _, dst in pairs}
    for record in stats.values():
        for name, table in record['tables'].items():
            check({table['new'], table['new']-16} & referenced, name+' missing code reference')
    data_refs = []
    for obj in entries.values():
        for k in (DC, '__DATA'):
            if k not in obj['segments']:
                continue
            _, size, start, _ = obj['segments'][k]
            for i, value in enumerate(read(start, size//8)):
                if value in moves:
                    va = start+i*8
                    check(va not in retired, 'unexpected nested vtable pointer')
                    edits[va] = struct.pack('<Q', moves[value])
                    added.add(va)
                    data_refs.append(va)
    for page_va, add_va, target in pairs:
        page_word, = struct.unpack('<I', edits[page_va])
        add_word, = struct.unpack('<I', edits[add_va])
        check(_page(page_va, page_word) + (add_word >> 10 & 4095) == target,
              'ADRP/ADD round trip')
    check(not retired.intersection(added), 'retired pointer reused')
    check(len(edits[shim_exec_vm]) <= shim_exec_size, 'adapter overflow')
    end = extra_vm
    for va, blob in sorted(edits.items()):
        check(end <= va and va+len(blob) <= extra_vm+len(extra), 'overlapping/outside edit '+hex(va))
        end = va+len(blob)
    for va, blob in edits.items():
        extra[va-extra_vm:va-extra_vm+len(blob)] = blob
    slides.difference_update(retired)
    slides.update(added)
    return dict(kexts=stats, data_bytes=cursor-vtable_pool_vm, shim_bytes=len(edits[shim_exec_vm]),
                pairs=pairs, data_refs=data_refs, pointer_sites=len(added))

