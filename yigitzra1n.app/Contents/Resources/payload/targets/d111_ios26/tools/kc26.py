"""Offline arm64 kernelcache primitives. All filesystem outputs stay under build/."""
import argparse
import base64
import ctypes as c
import gc
import hashlib
import json
import re
import struct
import xml.etree.ElementTree as ET
from pathlib import Path

TARGET = Path(__file__).resolve().parents[1]
REPO = TARGET.parents[1]
RAW = REPO / 'deps_ios26/raw'
BUILD = TARGET / 'build/d111_ios26'
REPO_BUILD = REPO / 'build/d111_ios26'
PLAN = BUILD / 'a10_23h250_bindings.json'
OUTPUT = BUILD / 'kernelcache_d111_26.7.5.im4p'
DRAFT = OUTPUT.with_suffix('.partial.im4p')
HOOK = BUILD / 'button_status.json'
UNRESOLVED = BUILD / 'unresolved.json'
TAGS = 'tvos26 15.8.8_d111ap 15.8.8_d101ap 16.6_d20 17.7_j171ap 17.7_j121ap 17.7.11_j121ap 18.7.13 26.7.5'.split()
EXT_SEGS = (
    ('__EXT_TEXT', '__TEXT', 1),
    ('__EXT_TEXT_EXEC', '__TEXT_EXEC', 5),
    ('__EXT_DATA_CONST', '__DATA_CONST', 1),
    ('__EXT_DATA', '__DATA', 3),
)
PAGE = 16384
LOAD = '_PrelinkExecutableLoadAddr'
KMOD = '_PrelinkKmodInfo'
SLIDE = '_PrelinkLinkKASLROffsets'
ARRAY = '_PrelinkInfoDictionary'


def check(ok, message):
    if not ok:
        raise ValueError(message)


def tlv(tag, data):
    n = len(data)
    size = n.to_bytes(max(1, (n.bit_length()+7)//8), 'big')
    return bytes([tag]) + (bytes([128+len(size)]) if n >= 128 else b'') + size + data


def fields(data, tags, trailing=False):
    pos = 0
    for tag in tags:
        kind, n = data[pos:pos+2]
        pos += 2
        check(kind == tag, 'unexpected DER tag %d' % kind)
        if n >= 128:
            width = n-128
            check(1 <= width <= 4, 'invalid DER length')
            n = int.from_bytes(data[pos:pos+width], 'big')
            pos += width
        check(pos+n <= len(data), 'truncated DER')
        yield data[pos:pos+n]
        pos += n
    check(trailing or pos == len(data), 'extra DER data')


def codec(src, size, encode=False):
    import sys as _sys
    if _sys.platform == 'darwin':
        lib = c.CDLL('/usr/lib/libcompression.dylib')
        call = lib.compression_encode_buffer if encode else lib.compression_decode_buffer
        call.restype = c.c_size_t
        dst = c.create_string_buffer(size+1)
        n = call(dst, size+1, bytes(src), len(src), None, 0x801)
        check(n and (encode or n == size), 'LZFSE size mismatch')
        return dst.raw[:n]
    # Linux fallback: use apfs-tool decode-lzfse for decode and pyimg4/lzfse for encode.
    import subprocess as _sp, tempfile as _tf
    apfs = Path(__file__).resolve().parents[3] / 'tools' / 'host_bin' / 'linux-x86_64' / 'apfs-tool'
    if not encode and apfs.is_file():
        with _tf.TemporaryDirectory(prefix='ygr_lzfse_') as td:
            inp = Path(td) / 'in.bin'
            outp = Path(td) / 'out.bin'
            inp.write_bytes(bytes(src))
            _sp.check_call([str(apfs), '-', 'decode-lzfse', str(inp), str(outp), str(size)])
            out = outp.read_bytes()
            check(len(out) == size, 'LZFSE decode size mismatch')
            return out
    try:
        import lzfse as _lzfse
        return _lzfse.compress(bytes(src)) if encode else _lzfse.decompress(bytes(src))
    except ImportError:
        pass
    import pyimg4 as _pyimg4
    if encode:
        im4p = _pyimg4.IM4P(fourcc='krnl', payload=bytes(src))
        im4p.payload.compress(_pyimg4.Compression.LZFSE)
        return bytes(im4p.payload.data)
    im4p = _pyimg4.IM4P(fourcc='krnl', payload=bytes(src))
    im4p.payload.decompress()
    out = bytes(im4p.payload.data)
    check(len(out) == size, 'LZFSE decode size mismatch')
    return out


def unpack(data):
    seq, = fields(data, [48])
    magic, typ, desc, payload = fields(seq, [22,22,22,4], True)
    check((magic, typ) == (b'IM4P', b'krnl'), 'invalid krnl')
    if payload.startswith(b'complzss'):
        if len(payload) >= 0x180:
            try:
                import lzss as _lzss
                cmp_len = int.from_bytes(payload[0x10:0x14], 'big')
                end = (0x180 + cmp_len) if cmp_len > 0 else len(payload)
                return bytes(_lzss.decompress(payload[0x180:end])), desc
            except ImportError:
                pass
        import pyimg4 as _pyimg4
        im4p = _pyimg4.IM4P(data)
        im4p.payload.decompress()
        return bytes(im4p.payload.data), desc
    magic, typ, desc, payload, meta = fields(seq, [22,22,22,4,48], True)
    alg, length = fields(meta, [2,2])
    size = int.from_bytes(length, 'big')
    check((magic,typ,alg) == (b'IM4P',b'krnl',b'\1') and 0 < size < 2**28, 'invalid krnl')
    return codec(payload, size), desc


def wrap(data, desc):
    size = len(data).to_bytes(4, 'big')
    return tlv(48, b'\x16\x04IM4P\x16\x04krnl' + tlv(22, desc) +
               tlv(4, codec(data, len(data)*2, True)) + tlv(48, b'\2\1\1'+tlv(2,size)))


def wrap_lzss(data, desc=b'yigitzra1n-a10-26.7.5'):
    import pyimg4 as _pyimg4
    desc_s = desc.decode('ascii', 'replace') if isinstance(desc, (bytes, bytearray)) else str(desc)
    im4p = _pyimg4.IM4P(fourcc='krnl', description=desc_s, payload=bytes(data))
    im4p.payload.compress(_pyimg4.Compression.LZSS)
    return bytes(im4p.output())


def commands(buf, start=0):
    magic, cpu, sub, kind, count, size = struct.unpack_from('<6I',buf,start)
    check(magic == 0xfeedfacf, 'invalid Mach-O at %#x' % start)
    p = start+32
    end = p+size
    check(end <= len(buf), 'truncated commands')
    for _ in range(count):
        cmd, n = struct.unpack_from('<II',buf,p)
        check(n >= 8 and n%8 == 0 and p+n <= end, 'bad command')
        yield cmd,p,n
        p += n
    check(p == end, 'bad sizeofcmds')


def segments(buf, start=0):
    result = {}
    for cmd,p,n in commands(buf,start):
        if cmd == 25:
            name = buf[p+8:p+24].split(b'\0')[0].decode()
            check(n == 72+80*struct.unpack_from('<I',buf,p+64)[0], 'bad section count')
            check(name not in result, 'duplicate '+name)
            result[name] = (*struct.unpack_from('<4Q',buf,p+24),p)
    return result


def source(tag, raw_dir=RAW):
    return (Path(raw_dir) / ('kernelcache_'+tag+'.im4p')).read_bytes()


def thin(data):
    if data.startswith(b'\xca\xfe\xba\xbe'):
        n,cpu,sub,start,size,align_bits = struct.unpack_from('>6I',data,4)
        check(n == 1 and start+size == len(data) and
              (cpu,sub) == struct.unpack_from('<II',data,start+4), 'bad FAT slice')
        return data[start:]
    return data


def kv(node):
    check(node.tag == 'dict' and len(node)%2 == 0, 'invalid dictionary')
    return {k.text:v for k,v in zip(node[::2],node[1::2])}


def metadata(buf, seg):
    _,_,f,n,_ = seg['__PRELINK_INFO']
    xml = buf[f:f+n].split(b'\0')[0]
    root = ET.fromstring(xml)
    if root.tag == 'plist':
        root = root[0]
    return xml, root


def ids(root):
    table = {}
    for el in root.iter():
        key,ref = el.get('ID'),el.get('IDREF')
        if key is not None:
            check(key not in table and key.isdecimal(), 'duplicate/invalid ID '+key)
            table[key] = el
        if ref is not None:
            check(ref in table and table[ref].tag == el.tag and key is None, 'broken IDREF '+ref)
    return table


def expand(node, table):
    if 'IDREF' in node.attrib:
        node = table[node.get('IDREF')]
    el = ET.Element(node.tag, {k:v for k,v in node.attrib.items() if k != 'ID'})
    el.text = node.text
    el.extend(expand(ch,table) for ch in node)
    return el


class Cache:
    def __init__(self, data, expand_nodes=True):
        self.digest = hashlib.sha256(data).hexdigest()
        raw,self.desc = unpack(data)
        self.b = b = thin(raw)
        del raw
        self.seg = segments(b)
        self.xml,self.root = metadata(b,self.seg)
        table = ids(self.root)
        self.nodes = {}
        self.info = {}
        for entry in kv(self.root)[ARRAY]:
            node = expand(entry,table)
            info = {k:v.text for k,v in kv(node).items()}
            bid = info['CFBundleIdentifier']
            if expand_nodes:
                self.nodes[bid] = node
            self.info[bid] = info
        self.cpu = struct.unpack_from('<II',b,4)
        self.version = re.search(rb'Darwin Kernel Version [^\0]+',b)[0].decode()
        self.syms = {}
        for cmd,p,n in commands(b):
            if cmd == 2:
                off,num,strings,sz = struct.unpack_from('<4I',b,p+8)
                for idx,t,sec,desc,va in struct.iter_unpack('<IBBHQ',b[off:off+16*num]):
                    if va and not t & 0xe0 and idx < sz:
                        self.syms[b[strings+idx:b.index(b'\0',strings+idx,strings+sz)].decode()] = va
        self.names = {v:k for k,v in self.syms.items()}
        self.slides = []
        if SLIDE in kv(self.root):
            raw_s = base64.b64decode(kv(self.root)[SLIDE].text)
            count, = struct.unpack_from('<I',raw_s)
            base = self.seg['__PRELINK_TEXT'][0]
            self.slides = sorted(base+i for i in struct.unpack('<%dI'%count,raw_s[4:]))

    def offset(self,va):
        for a,z,f,n,p in self.seg.values():
            if a <= va < a+n:
                return f+va-a
        raise ValueError('unmapped %#x'%va)

    def parts(self,bid):
        return segments(self.b,self.offset(int(self.info[bid][LOAD],0)))


class CachePool:
    """Bounded-memory kernelcache pool: keeps tvos26 + at most 1 active donor in RAM."""
    def __init__(self, raw_dir=RAW, expected_hashes=None):
        self.raw_dir = Path(raw_dir)
        self._pinned = {}
        self._active_tag = None
        self._active_cache = None
        self.meta = {}
        if expected_hashes:
            for tag in TAGS:
                raw = source(tag, self.raw_dir)
                check(hashlib.sha256(raw).hexdigest() == expected_hashes[tag],
                      'stale input ' + tag)
                del raw

    def __getitem__(self, tag):
        if tag in self._pinned:
            return self._pinned[tag]
        if self._active_tag == tag and self._active_cache is not None:
            return self._active_cache
        self._active_cache = None
        self._active_tag = None
        gc.collect()
        d = Cache(source(tag, self.raw_dir))
        self.meta[tag] = dict(
            sha256=d.digest, version=d.version, cpu=list(d.cpu),
            bundles=sorted(d.info), symbols=len(d.syms), slides=len(d.slides),
        )
        if tag == TAGS[0]:
            self._pinned[tag] = d
        else:
            self._active_tag = tag
            self._active_cache = d
        return d

    def inventory(self):
        for tag in TAGS:
            if tag not in self.meta:
                _ = self[tag]
        return {tag: self.meta[tag] for tag in TAGS}

    def keys(self):
        return list(TAGS)

    def __iter__(self):
        return iter(TAGS)

    def items(self):
        for tag in TAGS:
            yield tag, self[tag]


def align(n):
    return (n+PAGE-1) & -PAGE


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix+'.tmp')
    tmp.write_bytes(data)
    tmp.replace(path)


def report(path, obj):
    save(path, (json.dumps(obj, sort_keys=True, indent=2)+'\n').encode())


def strict(xml):
    check(b' />' not in xml and not re.search(rb'<dict\b[^>]*?/>',xml.replace(b'<dict IDREF=',b'<ref IDREF=')),
          'invalid OSUnserializeXML empty element')
    root = ET.fromstring(xml)
    ids(root)
    return root


def serialize(root):
    data = ET.tostring(root,encoding='utf-8').replace(b' />',b'/>')
    data = re.sub(rb'<(\w+)([^<>]*?)/>',
                  lambda m: m[0] if m[1] in (b'true',b'false') or b'IDREF=' in m[2]
                  else b'<'+m[1]+m[2]+b'></'+m[1]+b'>',data)
    strict(data)
    return data+b'\0'


def section_offsets(b,p):
    return range(p+72,p+struct.unpack_from('<I',b,p+4)[0],80)


def entry(main):
    try:
        main()
    except (ValueError, KeyError, IndexError, OSError, struct.error, ET.ParseError) as exc:
        raise SystemExit('error: '+str(exc))


def load_inputs(plan, raw_dir=RAW):
    return CachePool(raw_dir, {t: plan['inputs'][t]['sha256'] for t in TAGS})


def _allowed_out(path):
    rp = path.resolve()
    return any(base.resolve() in rp.parents for base in (BUILD, REPO_BUILD, TARGET / 'build', REPO / 'build'))


def options(stage):
    parser = argparse.ArgumentParser()
    if stage == 'verify':
        parser.add_argument('image', nargs='?', type=Path, default=None)
        parser.add_argument('--raw-dir', type=Path, default=RAW)
        parser.add_argument('--bindings', type=Path, default=None)
        parser.add_argument('--out', type=Path, default=None)
        parser.add_argument('--qc', action='store_true', help='Verify Qualcomm relinked kernelcache invariants')
        args = parser.parse_args()
        if args.image is None:
            args.image = args.out if args.out is not None else (OUTPUT if OUTPUT.exists() else DRAFT)
        if args.bindings is None:
            found = None
            for parent in (args.image.resolve().parent, *args.image.resolve().parents):
                cand = parent / PLAN.name
                if cand.is_file():
                    found = cand
                    break
                if parent == REPO.resolve():
                    break
            args.bindings = found or PLAN
        check(args.raw_dir.resolve().is_dir(), 'missing raw dir ' + str(args.raw_dir))
        return args

    parser.add_argument('--raw-dir', type=Path, default=RAW)
    parser.add_argument('--bindings', type=Path, default=PLAN if stage == 'build' else None)
    parser.add_argument('--out', type=Path, default=None)
    args = parser.parse_args()
    if stage == 'analyze':
        if args.out is None:
            args.out = args.bindings if args.bindings is not None else PLAN
        if args.bindings is None:
            args.bindings = args.out
    else:
        if args.out is None:
            args.out = OUTPUT
    check(args.raw_dir.resolve().is_dir(), 'missing raw dir ' + str(args.raw_dir))
    check(_allowed_out(args.out), 'output must stay under build/: ' + str(args.out))
    return args
