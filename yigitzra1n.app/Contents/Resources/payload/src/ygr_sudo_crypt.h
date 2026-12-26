#ifndef YGR_SUDO_CRYPT_H
#define YGR_SUDO_CRYPT_H

#include <CommonCrypto/CommonDigest.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static void ygr_sudo_zero(void *ptr, size_t len) {
    if (ptr && len > 0) {
        memset_s(ptr, len, 0, len);
    }
}

static void ygr_b64_from_24bit(char **cp, size_t *buflen, uint8_t b2, uint8_t b1, uint8_t b0, int n) {
    static const char b64t[] = "./0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz";
    uint32_t w = ((uint32_t)b2 << 16) | ((uint32_t)b1 << 8) | (uint32_t)b0;
    while (n-- > 0 && *buflen > 0) {
        *(*cp)++ = b64t[w & 0x3fU];
        (*buflen)--;
        w >>= 6;
    }
}

static int ygr_sha512_crypt(const char *key, const char *setting, char *out, size_t out_sz) {
    if (!key || !setting || !out || out_sz < 128) return -1;
    if (strncmp(setting, "$6$", 3) != 0) return -1;

    const char *p = setting + 3;
    unsigned long rounds = 5000UL;
    int rounds_custom = 0;
    if (strncmp(p, "rounds=", 7) == 0) {
        const char *num = p + 7;
        char *endp = NULL;
        errno = 0;
        unsigned long parsed = strtoul(num, &endp, 10);
        if (errno != 0 || endp == num || !endp || *endp != '$') return -1;
        if (parsed < 1000UL) parsed = 1000UL;
        if (parsed > 1000000UL) return -1;
        rounds = parsed;
        rounds_custom = 1;
        p = endp + 1;
    }

    size_t salt_len = strcspn(p, "$");
    if (salt_len > 16) salt_len = 16;
    char salt[17];
    memcpy(salt, p, salt_len);
    salt[salt_len] = '\0';

    size_t key_len = strlen(key);
    uint8_t alt_result[CC_SHA512_DIGEST_LENGTH];
    uint8_t temp_result[CC_SHA512_DIGEST_LENGTH];
    CC_SHA512_CTX ctx, alt_ctx;

    CC_SHA512_Init(&ctx);
    CC_SHA512_Update(&ctx, key, (CC_LONG)key_len);
    CC_SHA512_Update(&ctx, salt, (CC_LONG)salt_len);

    CC_SHA512_Init(&alt_ctx);
    CC_SHA512_Update(&alt_ctx, key, (CC_LONG)key_len);
    CC_SHA512_Update(&alt_ctx, salt, (CC_LONG)salt_len);
    CC_SHA512_Update(&alt_ctx, key, (CC_LONG)key_len);
    CC_SHA512_Final(alt_result, &alt_ctx);

    size_t cnt = key_len;
    while (cnt > CC_SHA512_DIGEST_LENGTH) {
        CC_SHA512_Update(&ctx, alt_result, CC_SHA512_DIGEST_LENGTH);
        cnt -= CC_SHA512_DIGEST_LENGTH;
    }
    CC_SHA512_Update(&ctx, alt_result, (CC_LONG)cnt);

    cnt = key_len;
    while (cnt > 0) {
        if (cnt & 1U) {
            CC_SHA512_Update(&ctx, alt_result, CC_SHA512_DIGEST_LENGTH);
        } else {
            CC_SHA512_Update(&ctx, key, (CC_LONG)key_len);
        }
        cnt >>= 1;
    }
    CC_SHA512_Final(alt_result, &ctx);

    uint8_t *p_bytes = (uint8_t *)malloc(key_len ? key_len : 1);
    uint8_t *s_bytes = (uint8_t *)malloc(salt_len ? salt_len : 1);
    if (!p_bytes || !s_bytes) {
        ygr_sudo_zero(alt_result, sizeof(alt_result));
        free(p_bytes);
        free(s_bytes);
        return -1;
    }

    CC_SHA512_Init(&alt_ctx);
    for (cnt = 0; cnt < key_len; cnt++) {
        CC_SHA512_Update(&alt_ctx, key, (CC_LONG)key_len);
    }
    CC_SHA512_Final(temp_result, &alt_ctx);

    uint8_t *cp = p_bytes;
    cnt = key_len;
    while (cnt > CC_SHA512_DIGEST_LENGTH) {
        memcpy(cp, temp_result, CC_SHA512_DIGEST_LENGTH);
        cp += CC_SHA512_DIGEST_LENGTH;
        cnt -= CC_SHA512_DIGEST_LENGTH;
    }
    if (cnt > 0) memcpy(cp, temp_result, cnt);

    CC_SHA512_Init(&alt_ctx);
    size_t s_iters = 16 + (size_t)alt_result[0];
    for (cnt = 0; cnt < s_iters; cnt++) {
        CC_SHA512_Update(&alt_ctx, salt, (CC_LONG)salt_len);
    }
    CC_SHA512_Final(temp_result, &alt_ctx);

    cp = s_bytes;
    cnt = salt_len;
    while (cnt > CC_SHA512_DIGEST_LENGTH) {
        memcpy(cp, temp_result, CC_SHA512_DIGEST_LENGTH);
        cp += CC_SHA512_DIGEST_LENGTH;
        cnt -= CC_SHA512_DIGEST_LENGTH;
    }
    if (cnt > 0) memcpy(cp, temp_result, cnt);

    for (unsigned long r = 0; r < rounds; r++) {
        CC_SHA512_Init(&ctx);
        if (r & 1UL) {
            CC_SHA512_Update(&ctx, p_bytes, (CC_LONG)key_len);
        } else {
            CC_SHA512_Update(&ctx, alt_result, CC_SHA512_DIGEST_LENGTH);
        }
        if (r % 3UL != 0) {
            CC_SHA512_Update(&ctx, s_bytes, (CC_LONG)salt_len);
        }
        if (r % 7UL != 0) {
            CC_SHA512_Update(&ctx, p_bytes, (CC_LONG)key_len);
        }
        if (r & 1UL) {
            CC_SHA512_Update(&ctx, alt_result, CC_SHA512_DIGEST_LENGTH);
        } else {
            CC_SHA512_Update(&ctx, p_bytes, (CC_LONG)key_len);
        }
        CC_SHA512_Final(alt_result, &ctx);
    }

    int n = 0;
    if (rounds_custom) {
        n = snprintf(out, out_sz, "$6$rounds=%lu$%s$", rounds, salt);
    } else {
        n = snprintf(out, out_sz, "$6$%s$", salt);
    }
    if (n < 0 || (size_t)n >= out_sz - 87) {
        ygr_sudo_zero(p_bytes, key_len);
        ygr_sudo_zero(s_bytes, salt_len);
        ygr_sudo_zero(alt_result, sizeof(alt_result));
        ygr_sudo_zero(temp_result, sizeof(temp_result));
        free(p_bytes);
        free(s_bytes);
        return -1;
    }

    char *w = out + n;
    size_t rem = out_sz - (size_t)n - 1;
    ygr_b64_from_24bit(&w, &rem, alt_result[0],  alt_result[21], alt_result[42], 4);
    ygr_b64_from_24bit(&w, &rem, alt_result[22], alt_result[43], alt_result[1],  4);
    ygr_b64_from_24bit(&w, &rem, alt_result[44], alt_result[2],  alt_result[23], 4);
    ygr_b64_from_24bit(&w, &rem, alt_result[3],  alt_result[24], alt_result[45], 4);
    ygr_b64_from_24bit(&w, &rem, alt_result[25], alt_result[46], alt_result[4],  4);
    ygr_b64_from_24bit(&w, &rem, alt_result[47], alt_result[5],  alt_result[26], 4);
    ygr_b64_from_24bit(&w, &rem, alt_result[6],  alt_result[27], alt_result[48], 4);
    ygr_b64_from_24bit(&w, &rem, alt_result[28], alt_result[49], alt_result[7],  4);
    ygr_b64_from_24bit(&w, &rem, alt_result[50], alt_result[8],  alt_result[29], 4);
    ygr_b64_from_24bit(&w, &rem, alt_result[9],  alt_result[30], alt_result[51], 4);
    ygr_b64_from_24bit(&w, &rem, alt_result[31], alt_result[52], alt_result[10], 4);
    ygr_b64_from_24bit(&w, &rem, alt_result[53], alt_result[11], alt_result[32], 4);
    ygr_b64_from_24bit(&w, &rem, alt_result[12], alt_result[33], alt_result[54], 4);
    ygr_b64_from_24bit(&w, &rem, alt_result[34], alt_result[55], alt_result[13], 4);
    ygr_b64_from_24bit(&w, &rem, alt_result[56], alt_result[14], alt_result[35], 4);
    ygr_b64_from_24bit(&w, &rem, alt_result[15], alt_result[36], alt_result[57], 4);
    ygr_b64_from_24bit(&w, &rem, alt_result[37], alt_result[58], alt_result[16], 4);
    ygr_b64_from_24bit(&w, &rem, alt_result[59], alt_result[17], alt_result[38], 4);
    ygr_b64_from_24bit(&w, &rem, alt_result[18], alt_result[39], alt_result[60], 4);
    ygr_b64_from_24bit(&w, &rem, alt_result[40], alt_result[61], alt_result[19], 4);
    ygr_b64_from_24bit(&w, &rem, alt_result[62], alt_result[20], alt_result[41], 4);
    ygr_b64_from_24bit(&w, &rem, 0,              0,              alt_result[63], 2);
    *w = '\0';

    ygr_sudo_zero(p_bytes, key_len);
    ygr_sudo_zero(s_bytes, salt_len);
    ygr_sudo_zero(alt_result, sizeof(alt_result));
    ygr_sudo_zero(temp_result, sizeof(temp_result));
    free(p_bytes);
    free(s_bytes);
    return 0;
}

static int ygr_hash_is_usable(const char *h) {
    if (!h) return 0;
    size_t len = strlen(h);
    if (len < 13) return 0;
    if (h[0] == '*' || h[0] == '!' || h[0] == 'x') return 0;
    return 1;
}

static int ygr_read_root_hash_from_file(const char *path, char *out, size_t out_sz) {
    struct stat st;
    if (stat(path, &st) != 0 || !S_ISREG(st.st_mode)) return 0;
    if (st.st_uid != 0 || (st.st_mode & 022) != 0) return 0;
    FILE *fp = fopen(path, "r");
    if (!fp) return 0;
    char line[1024];
    int found = 0;
    while (fgets(line, sizeof(line), fp) != NULL) {
        if (strncmp(line, "root:", 5) != 0) continue;
        char *p1 = line + 5;
        char *p2 = strchr(p1, ':');
        if (!p2) continue;
        *p2 = '\0';
        if (ygr_hash_is_usable(p1) && strlen(p1) < out_sz) {
            snprintf(out, out_sz, "%s", p1);
            found = 1;
        }
        break;
    }
    ygr_sudo_zero(line, sizeof(line));
    fclose(fp);
    return found;
}

static int ygr_sudo_verify_hash(const char *pw, const char *hash) {
    if (!pw || !ygr_hash_is_usable(hash)) return -1;
    size_t hlen = strlen(hash);

    if (strncmp(hash, "$6$", 3) == 0) {
        char calc[256];
        if (ygr_sha512_crypt(pw, hash, calc, sizeof(calc)) != 0) {
            ygr_sudo_zero(calc, sizeof(calc));
            return -1;
        }
        int ok = (strlen(calc) == hlen && timingsafe_bcmp(calc, hash, hlen) == 0);
        ygr_sudo_zero(calc, sizeof(calc));
        return ok ? 1 : 0;
    }

    typedef char *(*crypt_fn_t)(const char *, const char *);
    if (hash[0] != '$' && hlen == 13) {
        void *sys_h = dlopen("/usr/lib/libSystem.B.dylib", RTLD_LAZY);
        crypt_fn_t fn = sys_h ? (crypt_fn_t)dlsym(sys_h, "crypt") : NULL;
        if (!fn) return -1;
        char *res = fn(pw, hash);
        if (!res) return 0;
        int ok = (strlen(res) == hlen && timingsafe_bcmp(res, hash, hlen) == 0);
        return ok ? 1 : 0;
    }

    if (hash[0] == '$') {
        const char *lib_paths[] = {
            "/private/var/jb/usr/lib/libcrypt.2.dylib",
            "/usr/local/procursus/usr/lib/libcrypt.2.dylib",
            NULL
        };
        for (int i = 0; lib_paths[i]; i++) {
            struct stat st;
            if (lstat(lib_paths[i], &st) != 0 || !S_ISREG(st.st_mode)) continue;
            if (st.st_uid != 0 || (st.st_mode & 022) != 0) continue;
            void *h = dlopen(lib_paths[i], RTLD_LAZY);
            if (!h) continue;
            crypt_fn_t fn = (crypt_fn_t)dlsym(h, "crypt");
            if (!fn) continue;
            char *res = fn(pw, hash);
            if (!res) return 0;
            int ok = (strlen(res) == hlen && timingsafe_bcmp(res, hash, hlen) == 0);
            return ok ? 1 : 0;
        }
    }
    return -1;
}

static int ygr_sudo_verify_root_password(const char *pw) {
    static const char *const files[] = {
        "/private/var/jb/etc/master.passwd",
        "/usr/local/procursus/etc/master.passwd",
        "/etc/master.passwd",
        NULL
    };
    char hash[512];
    int got = 0;
    for (int i = 0; files[i]; i++) {
        if (ygr_read_root_hash_from_file(files[i], hash, sizeof(hash))) {
            got = 1;
            break;
        }
    }
    if (!got) {
        ygr_sudo_zero(hash, sizeof(hash));
        return -1;
    }
    int rc = ygr_sudo_verify_hash(pw, hash);
    ygr_sudo_zero(hash, sizeof(hash));
    return rc;
}

#endif
