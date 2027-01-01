"""Local checks for the A10 display compatibility path, without firmware inputs."""
import os
import platform
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import a10_pipeline_ios26 as pipeline
from a10_vtable_upgrade_ios26 import _adapter
import verify_arm64_clean as verifier
import ygr_arm64_retarget_26 as rt
import ygr_extract_agx_runnable as agx


def fixture(section=b"text_env", protection=5):
    """Minimal arm64e image with an unflagged, file-backed custom section."""
    base = 0x100000000
    buf = bytearray(0x4000)
    struct.pack_into("<8I", buf, 0, rt.MH_MAGIC_64, rt.CPU_TYPE_ARM64, 2, 2, 1, 152, 0, 0)
    struct.pack_into("<II16s4Q4I", buf, 32, rt.LC_SEGMENT_64, 152, b"__TEXT",
                     base, len(buf), 0, len(buf), 5, protection, 1, 0)
    struct.pack_into("<16s16sQQII", buf, 104, section, b"__TEXT", base+512, 8, 512, 2)
    struct.pack_into("<II", buf, 512, 0xd65f0bff, 0xd65f0fff)
    return buf


class DisplayTests(unittest.TestCase):
    def test_text_env(self):
        buf = fixture()
        self.assertEqual(verifier.verify_thin_macho_bytes(buf, "before")["opcodes"], 2)
        out, counts, _ = rt.retarget_macho_bytes(buf, "test")
        self.assertEqual(counts["pac"], 2)
        self.assertEqual(struct.unpack_from("<II", out, 512), (rt.INSN_RET, rt.INSN_RET))
        self.assertEqual(verifier.verify_thin_macho_bytes(out, "after")["opcodes"], 0)

    def test_noncode_unchanged(self):
        for buf in (fixture(b"__const"), fixture(b"text_env_extra"), fixture(protection=1)):
            old = buf[512:520]
            out, counts, _ = rt.retarget_macho_bytes(buf, "test")
            self.assertEqual(out[512:520], old)
            self.assertEqual(counts["pac"], 0)

    def test_build_cache(self):
        expected_stamps = {
            "root.dmg": "23H250-root-v1\n",
            "os.dmg": "23H250-quartzcore-mg-a10-v2\n",
            "app.dmg": "23H250-app-v1\n",
        }
        with tempfile.TemporaryDirectory() as td:
            stamp = Path(td) / "stamp"
            for name, exp_stamp in expected_stamps.items():
                self.assertEqual(pipeline._image_stamp(name), exp_stamp)
                min_sz = pipeline.IMAGE_MIN_BYTES[name]
                image = Path(td) / name
                image.touch()
                stamp.write_text(exp_stamp)
                self.assertFalse(pipeline._image_current(image, stamp), f"0-byte {name} must fail")
                with image.open("wb") as fh:
                    os.ftruncate(fh.fileno(), min_sz - 1)
                self.assertFalse(pipeline._image_current(image, stamp), f"undersized {name} must fail")
                with image.open("wb") as fh:
                    os.ftruncate(fh.fileno(), min_sz)
                stamp.write_text("ok\n")
                self.assertFalse(pipeline._image_current(image, stamp), f"stale stamp on {name} must fail")
                stamp.write_text(exp_stamp)
                self.assertTrue(pipeline._image_current(image, stamp), f"valid {name} must pass")

    def test_dispatch_branch(self):
        for dest in (0x3000, 0x70000):
            code = agx.dispatch_bridge(0x5000, dest)
            self.assertEqual(agx.branch(0x5000+len(code)-16, agx.u32(code, len(code)-16)), dest)
            self.assertEqual(agx.u32(code, len(code)-4), rt.INSN_RET)
        with self.assertRaises((ValueError, RuntimeError)):
            agx.dispatch_bridge(0, 0x8000000+4096)

    @unittest.skipUnless(platform.system() == "Darwin" and platform.machine() == "arm64"
                         and shutil.which("clang"), "requires arm64 macOS clang")
    def test_native_swap_adapter(self):
        # Run the actual generated thunk between a simulated method prologue
        # and the resume PC. x19 must replay the displaced input-pointer load.
        code = _adapter(0, len(_adapter(0, 0)))
        asm = (".text\n.globl _compact\n.p2align 2\n_compact:\n"
               "stp x19,x30,[sp,#-16]!\nmov x2,x0\n")
        asm += "".join(".long 0x%08x\n" % word for word, in struct.iter_unpack("<I", code))
        asm += "mov x0,x19\nldp x19,x30,[sp],#16\nret\n"
        c = r"""
#include <assert.h>
#include <stdint.h>
#include <string.h>
typedef struct {
    uint8_t pad[48], *input;
    uint32_t length, guard;
    void *descriptor;
} Args;
void *compact(Args *);
int main(void) {
    uint8_t raw[0x5a8], expected[sizeof raw], *p=raw+16, *q=expected+16;
    for(unsigned i=0;i<sizeof raw;i++) raw[i]=(uint8_t)(i*17+i/251);
    memcpy(expected,raw,sizeof raw);
    Args a={{0},0,0x588,0xdeadbeef,expected};
    assert(compact(&a)==0 && a.length==0x588);
    a.input=p;
    a.length=0x514;
    assert(compact(&a)==p && a.length==0x514 && !memcmp(raw,expected,sizeof raw));
    a.length=0x588;
    memcpy(q+0x35d,p+0x35e,0x31);
    memcpy(q+0x38e,p+0x390,0x82);
    memcpy(q+0x410,p+0x422,0x102);
    q[0x512]=q[0x513]=0;
    assert(compact(&a)==p && a.length==0x514 && !memcmp(raw,expected,sizeof raw));
    assert(a.guard==0xdeadbeef && a.descriptor==expected && a.input==p);
    return 0;
}
"""
        self.run_native(asm, c)

    @unittest.skipUnless(platform.system() == "Darwin" and platform.machine() == "arm64"
                         and shutil.which("clang"), "requires arm64 macOS clang")
    def test_native_dispatch(self):
        # The generated BL calls a test callback immediately after the bridge.
        # Exercise the MTLSize ABI without linking any Apple driver.
        code = agx.dispatch_bridge(0, len(agx.dispatch_bridge(0, 0)))
        asm = ".text\n.globl _dispatch_test\n.p2align 2\n_dispatch_test:\n"
        asm += "".join(".long 0x%08x\n" % word for word, in struct.iter_unpack("<I", code))
        asm += "b _receive\n"
        c = r"""
#include <assert.h>
#include <stdint.h>
#include <string.h>
typedef struct { uint64_t d[3]; } Size;
static Size g, t;
static int calls;
void dispatch_test(void *, void *, Size *, Size *);
void receive(void *s, void *cmd, Size *result, Size *group) {
    assert(s==&g && cmd==&t && group==&t && result!=&g);
    for(int i=0;i<3;i++)
        assert(result->d[i]==g.d[i]/t.d[i]+(g.d[i]%t.d[i]!=0));
    calls++;
}
int main(void) {
    for(unsigned i=1;i<=128;i++) {
        Size grid={{1920,1081,UINT64_MAX}}, group={{i,8,3}};
        g=grid; t=group;
        dispatch_test(&g,&t,&g,&t);
        assert(calls==i && !memcmp(&g,&grid,sizeof(g)) && !memcmp(&t,&group,sizeof(t)));
    }
    for(int i=0;i<3;i++) {
        t=(Size){{4,4,1}};
        t.d[i]=0;
        dispatch_test(&g,&t,&g,&t);
        assert(calls==128);
    }
    return 0;
}
"""
        self.run_native(asm, c)

    @staticmethod
    def run_native(asm, c):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            (p/"test.s").write_text(asm)
            (p/"main.c").write_text(c)
            subprocess.run(["clang", "test.s", "main.c", "-o", "test"], cwd=td, check=True)
            subprocess.run(["./test"], cwd=td, check=True)


if __name__ == "__main__":
    unittest.main()
