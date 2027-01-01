/* A10 display capabilities in the 23H250 QuartzCore __TEXT mapping.
 * Called only for the matching install name. Addresses are derived from
 * the Mach-O sections and branch targets, never the subcache number.
 */
#ifndef YGR_QUARTZCORE_A10_H
#define YGR_QUARTZCORE_A10_H

static uint32_t qc_mov_w(unsigned reg, unsigned value) {
    return 0x52800000u | (value << 5) | reg;
}

static uint32_t qc_store_x(unsigned src, unsigned base, unsigned offset) {
    return 0xf9000000u | ((offset / 8u) << 10) | (base << 5) | src;
}

static uint32_t qc_store_q(unsigned src, unsigned base, unsigned offset) {
    return 0x3d800000u | ((offset / 16u) << 10) | (base << 5) | src;
}

static int qc_display_profile(DscFile *f, size_t text, size_t len,
                              size_t constants, size_t clen, int verify_only) {
    enum { T7000 = 0x7000, T8010 = 0x8010, T8011 = 0x8011, T8020 = 0x8020 };
    if (!text || !constants || text > f->size || len > f->size - text ||
        constants > f->size || clen > f->size - constants) return -1;

    const uint8_t *b = f->buf;
    size_t select = 0, limit = 0, count = 0, tables[7], ntables = 0;
    const size_t end = text + len;
    /* The three SoC comparisons have different register assignments.
     * Match their consumers too, including the 2/3 and 8/4 selections. */
    for (size_t p = text; p + 28 <= end; p += 4) {
        uint32_t ins = rd_u32(b + p);
        if ((ins == qc_mov_w(10, T8020) || ins == qc_mov_w(10, T8010)) &&
            rd_u32(b+p+4) == 0xeb0a029fu &&             /* cmp x20, x10 */
            (rd_u32(b+p+8) & 0xff00001fu) == 0x54000000u &&
            rd_u32(b+p+12) == qc_mov_w(10, 0x8027) &&
            rd_u32(b+p+16) == rd_u32(b+p+4) &&
            rd_u32(b+p+24) == qc_mov_w(10, 0x8030)) {
            if (select) return -1;
            select = p;
        }
        if (ins != qc_mov_w(8, T8011)) continue;
        if (rd_u32(b+p+4) == 0xeb08029fu &&             /* cmp x20, x8 */
            rd_u32(b+p+8) == qc_mov_w(8, 2) &&
            rd_u32(b+p+12) == 0x1a880508u &&           /* cinc w8,w8,ne */
            rd_u32(b+p+24) == (0xb9000000u | (0x6d0u/4 << 10) | (26u<<5) | 8u)) {
            if (limit) return -1;
            limit = p + 16;
        }
        if (rd_u32(b+p+4) == 0xeb08001fu &&             /* cmp x0, x8 */
            rd_u32(b+p+12) == 0xfa481004u &&           /* ccmp x0,x8,#4,ne */
            rd_u32(b+p+16) == qc_mov_w(8, 8) &&
            rd_u32(b+p+20) == qc_mov_w(9, 4) &&
            rd_u32(b+p+24) == 0x1a880128u) {           /* csel w8,w9,w8,eq */
            if (count) return -1;
            count = p + 8;
        }
    }
    if (!select || !limit || !count || limit <= select || limit - select > 4096) return -1;

    /* Follow the forward B.EQ to an eight-word case with a shared exit. */
    unsigned disp = (rd_u32(b+select+8) >> 5) & 0x7ffffu;
    size_t body = select + 8 + 4 * disp;
    if (!disp || body + 36 > limit || (rd_u32(b+body+32) >> 26) != 5) return -1;
    int applied = rd_u32(b+select) == qc_mov_w(10, T8010);
    if (verify_only && !applied) return -1;
    /* Only the paired chip lists are relevant. Leave the 7000/8301 list alone. */
    for (size_t p = constants; p + 16 <= constants + clen; p += 8) {
        uint64_t chip = rd_u64(b+p);
        if ((chip == T7000 || chip == T8010) && rd_u64(b+p+8) == T8011) {
            if (ntables == 7 || chip != (applied ? T8010 : T7000)) return -1;
            tables[ntables++] = p;
        }
    }
    if (ntables != 7) return -1;
    /* Materialize the double in the register already used by the case.
     * These are the two lower scale bounds (initially 1/4 and 1). */
    const double scale = 10.0 / 13.0;
    uint64_t bits;
    memcpy(&bits, &scale, sizeof(bits));
    uint32_t code[8];
    for (unsigned i = 0; i < 4; i++) {
        uint32_t imm = (uint32_t)(bits >> (16*i)) & 0xffffu;
        code[i] = (i ? 0xf2800000u : 0xd2800000u) | (i << 21) | (imm << 5) | 10u;
    }
    code[4] = qc_store_x(10, 19, 0x74d0);
    code[5] = qc_store_x(10, 19, 0x74f8);
    code[6] = code[7] = INSN_NOP;
    /* CINC preserves NZCV from CMP x20,x8 (T8011). Use 1 below T8011,
     * 2 at T8011 and 3 above. CSINC selects its first operand on HS. */
    uint32_t csinc = 0x1a800400u | (31u << 16) | (8u << 5) | 8u;
    if (applied) {
        for (unsigned i = 0; i < 8; i++) if (rd_u32(b+body+4*i) != code[i]) return -1;
        if (rd_u32(b+limit) != INSN_NOP || rd_u32(b+limit+4) != (csinc | (2u << 12)) ||
            rd_u32(b+count) != qc_mov_w(8, T8010)) return -1;
        return 0;
    }
    /* Check the stock case before writing any field. */
    if ((rd_u32(b+body) & 0x9f00001fu) != 0x9000000au ||
        (rd_u32(b+body+4) & 0xffc003ffu) != (0x3dc00000u | 10u<<5) ||
        rd_u32(b+body+8) != qc_store_q(0,19,0x7460) ||
        rd_u32(b+body+12) != qc_mov_w(10,2160) ||
        rd_u32(b+body+16) != qc_store_x(10,19,0x7480) ||
        (rd_u32(b+body+20) & 0x9f00001fu) != 0x9000000au ||
        rd_u32(b+body+24) != rd_u32(b+body+4) + (1u<<10) ||
        rd_u32(b+body+28) != qc_store_q(0,19,0x7470) ||
        rd_u32(b+limit) != 0xf1401e9fu ||               /* cmp x20, #0x7000 */
        rd_u32(b+limit+4) != (csinc | (1u << 12)) ||
        rd_u32(b+count) != qc_mov_w(8, T7000)) return -1;

    write_u32_tracked(f,select,qc_mov_w(10,T8010));
    for (unsigned i = 0; i < 8; i++) write_u32_tracked(f,body+4*i,code[i]);
    write_u32_tracked(f,limit,INSN_NOP);
    write_u32_tracked(f,limit+4,csinc | (2u << 12));
    write_u32_tracked(f,count,qc_mov_w(8,T8010));
    for (size_t i = 0; i < ntables; i++) write_u64_tracked(f,tables[i],T8010);
    return 0;
}
#endif
