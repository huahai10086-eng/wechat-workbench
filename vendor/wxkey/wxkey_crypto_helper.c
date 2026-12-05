/*
 * wxkey_crypto_helper.c
 *
 * macOS arm64 native SQLCipher 4 Page-1 HMAC & WeChat V4 Image Header verifier
 * Adapted from r266-tech/wxkey (MIT License, internal/verify/verify.go & cmd/wxkey/imgkey.go).
 *
 * Security invariants:
 * - Zero network, zero file writes, zero process attachment.
 * - Reads inputs strictly from stdin (never argv) so process command-line inspection
 *   never exposes candidate bytes, and wipes stack buffers with memset_s before exit.
 */

#define __STDC_WANT_LIB_EXT1__ 1
#include <CommonCrypto/CommonCryptor.h>
#include <CommonCrypto/CommonHMAC.h>
#include <CommonCrypto/CommonKeyDerivation.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum {
    WX_PAGE_SIZE = 4096,
    WX_SALT_SIZE = 16,
    WX_KEY_SIZE = 32,
    WX_HMAC_SIZE = 64,
    WX_KDF_ITER = 256000
};

static int hex_nibble(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

static bool hex_to_bytes(const char *hex, size_t hex_len, uint8_t *out, size_t out_len) {
    if (hex_len != out_len * 2) return false;
    for (size_t i = 0; i < out_len; i++) {
        int hi = hex_nibble(hex[i * 2]);
        int lo = hex_nibble(hex[i * 2 + 1]);
        if (hi < 0 || lo < 0) return false;
        out[i] = (uint8_t)((hi << 4) | lo);
    }
    return true;
}

static void bytes_to_hex(const uint8_t *in, size_t in_len, char *out) {
    static const char digits[] = "0123456789abcdef";
    for (size_t i = 0; i < in_len; i++) {
        out[i * 2] = digits[(in[i] >> 4) & 0x0F];
        out[i * 2 + 1] = digits[in[i] & 0x0F];
    }
    out[in_len * 2] = '\0';
}

static void wipe_buf(void *ptr, size_t len) {
#if defined(__APPLE__)
    (void)memset_s(ptr, len, 0, len);
#else
    volatile uint8_t *p = (volatile uint8_t *)ptr;
    while (len--) *p++ = 0;
#endif
}

static bool verify_mac(const uint8_t enc_key[WX_KEY_SIZE], const uint8_t page1[WX_PAGE_SIZE]) {
    uint8_t mac_salt[WX_SALT_SIZE];
    uint8_t mac_key[WX_KEY_SIZE];
    uint8_t digest[WX_HMAC_SIZE];

    for (size_t i = 0; i < WX_SALT_SIZE; i++) {
        mac_salt[i] = page1[i] ^ 0x3A;
    }
    int rc = CCKeyDerivationPBKDF(
        kCCPBKDF2,
        (const char *)enc_key,
        WX_KEY_SIZE,
        mac_salt,
        WX_SALT_SIZE,
        kCCPRFHmacAlgSHA512,
        2,
        mac_key,
        WX_KEY_SIZE
    );
    if (rc != kCCSuccess) {
        wipe_buf(mac_key, sizeof(mac_key));
        return false;
    }

    CCHmacContext ctx;
    CCHmacInit(&ctx, kCCHmacAlgSHA512, mac_key, WX_KEY_SIZE);
    CCHmacUpdate(&ctx, page1 + WX_SALT_SIZE, WX_PAGE_SIZE - WX_SALT_SIZE - WX_HMAC_SIZE);
    const uint8_t page_num_le[4] = {1, 0, 0, 0};
    CCHmacUpdate(&ctx, page_num_le, sizeof(page_num_le));
    CCHmacFinal(&ctx, digest);

    uint8_t diff = 0;
    const uint8_t *stored = page1 + (WX_PAGE_SIZE - WX_HMAC_SIZE);
    for (size_t i = 0; i < WX_HMAC_SIZE; i++) {
        diff |= (uint8_t)(digest[i] ^ stored[i]);
    }
    wipe_buf(mac_key, sizeof(mac_key));
    wipe_buf(digest, sizeof(digest));
    return diff == 0;
}

static bool derive_and_verify_password(
    const uint8_t password[WX_KEY_SIZE],
    const uint8_t page1[WX_PAGE_SIZE],
    uint8_t out_enc[WX_KEY_SIZE]
) {
    int rc = CCKeyDerivationPBKDF(
        kCCPBKDF2,
        (const char *)password,
        WX_KEY_SIZE,
        page1,
        WX_SALT_SIZE,
        kCCPRFHmacAlgSHA512,
        WX_KDF_ITER,
        out_enc,
        WX_KEY_SIZE
    );
    if (rc != kCCSuccess) {
        wipe_buf(out_enc, WX_KEY_SIZE);
        return false;
    }
    if (!verify_mac(out_enc, page1)) {
        wipe_buf(out_enc, WX_KEY_SIZE);
        return false;
    }
    return true;
}

static bool verify_image_aes16(const uint8_t key16[16], const uint8_t encrypted16[16]) {
    uint8_t decoded[16];
    size_t moved = 0;
    CCCryptorStatus st = CCCrypt(
        kCCDecrypt,
        kCCAlgorithmAES,
        kCCOptionECBMode,
        key16,
        16,
        NULL,
        encrypted16,
        16,
        decoded,
        sizeof(decoded),
        &moved
    );
    bool ok = false;
    if (st == kCCSuccess && moved == 16) {
        if (decoded[0] == 0xFF && decoded[1] == 0xD8 && decoded[2] == 0xFF) {
            ok = true;
        } else if (decoded[0] == 0x89 && decoded[1] == 0x50 && decoded[2] == 0x4E && decoded[3] == 0x47) {
            ok = true;
        } else if (memcmp(decoded, "wxgf", 4) == 0) {
            ok = true;
        }
    }
    wipe_buf(decoded, sizeof(decoded));
    return ok;
}

static void trim_eol(char *line) {
    size_t n = strlen(line);
    while (n > 0 && (line[n - 1] == '\n' || line[n - 1] == '\r')) {
        line[--n] = '\0';
    }
}

typedef struct {
    char rel[512];
    uint8_t page1[WX_PAGE_SIZE];
} db_entry_t;

static int run_verify_page1(void) {
    char mode_buf[64];
    char cand_buf[256];
    if (!fgets(mode_buf, sizeof(mode_buf), stdin)) return 2;
    if (!fgets(cand_buf, sizeof(cand_buf), stdin)) return 2;
    trim_eol(mode_buf);
    trim_eol(cand_buf);

    uint8_t candidate[WX_KEY_SIZE];
    if (!hex_to_bytes(cand_buf, strlen(cand_buf), candidate, WX_KEY_SIZE)) {
        wipe_buf(cand_buf, sizeof(cand_buf));
        return 2;
    }
    wipe_buf(cand_buf, sizeof(cand_buf));

    bool try_enc = (strcmp(mode_buf, "auto") == 0 || strcmp(mode_buf, "enc_key") == 0);
    bool try_pw = (strcmp(mode_buf, "auto") == 0 || strcmp(mode_buf, "password") == 0);
    if (!try_enc && !try_pw) {
        wipe_buf(candidate, sizeof(candidate));
        return 2;
    }

    size_t cap = 64;
    size_t count = 0;
    db_entry_t *entries = (db_entry_t *)calloc(cap, sizeof(db_entry_t));
    if (!entries) {
        wipe_buf(candidate, sizeof(candidate));
        return 1;
    }

    size_t line_cap = 16384;
    char *line = (char *)malloc(line_cap);
    if (!line) {
        free(entries);
        wipe_buf(candidate, sizeof(candidate));
        return 1;
    }

    while (fgets(line, (int)line_cap, stdin)) {
        trim_eol(line);
        if (line[0] == '\0') continue;
        char *tab = strchr(line, '\t');
        if (!tab) continue;
        *tab = '\0';
        const char *rel = line;
        const char *p1_hex = tab + 1;
        if (count == cap) {
            size_t next_cap = cap * 2;
            db_entry_t *grown = (db_entry_t *)realloc(entries, next_cap * sizeof(db_entry_t));
            if (!grown) break;
            entries = grown;
            cap = next_cap;
        }
        strncpy(entries[count].rel, rel, sizeof(entries[count].rel) - 1);
        entries[count].rel[sizeof(entries[count].rel) - 1] = '\0';
        if (hex_to_bytes(p1_hex, strlen(p1_hex), entries[count].page1, WX_PAGE_SIZE)) {
            count++;
        }
    }
    free(line);

    char salt_hex[WX_SALT_SIZE * 2 + 1];
    char key_hex[WX_KEY_SIZE * 2 + 1];

    if (try_enc) {
        bool any_enc = false;
        for (size_t i = 0; i < count; i++) {
            if (verify_mac(candidate, entries[i].page1)) {
                bytes_to_hex(entries[i].page1, WX_SALT_SIZE, salt_hex);
                bytes_to_hex(candidate, WX_KEY_SIZE, key_hex);
                printf("%s\t%s\t%s\tenc_key\n", entries[i].rel, salt_hex, key_hex);
                any_enc = true;
            }
        }
        if (any_enc) {
            wipe_buf(key_hex, sizeof(key_hex));
            wipe_buf(candidate, sizeof(candidate));
            free(entries);
            return 0;
        }
    }

    if (try_pw) {
        uint8_t derived[WX_KEY_SIZE];
        for (size_t i = 0; i < count; i++) {
            if (derive_and_verify_password(candidate, entries[i].page1, derived)) {
                bytes_to_hex(entries[i].page1, WX_SALT_SIZE, salt_hex);
                bytes_to_hex(derived, WX_KEY_SIZE, key_hex);
                printf("%s\t%s\t%s\tpassword\n", entries[i].rel, salt_hex, key_hex);
                wipe_buf(derived, sizeof(derived));
            }
        }
        wipe_buf(key_hex, sizeof(key_hex));
    }

    wipe_buf(candidate, sizeof(candidate));
    free(entries);
    return 0;
}

static int run_verify_img_aes(void) {
    char line[512];
    while (fgets(line, sizeof(line), stdin)) {
        trim_eol(line);
        if (line[0] == '\0') continue;
        char *tab = strchr(line, '\t');
        if (!tab) continue;
        *tab = '\0';
        const char *cand = line;
        const char *enc_hex = tab + 1;
        if (strlen(cand) < 16) continue;
        uint8_t enc16[16];
        if (!hex_to_bytes(enc_hex, strlen(enc_hex), enc16, sizeof(enc16))) continue;
        if (verify_image_aes16((const uint8_t *)cand, enc16)) {
            char out16[17];
            memcpy(out16, cand, 16);
            out16[16] = '\0';
            printf("%s\n", out16);
            wipe_buf(out16, sizeof(out16));
            wipe_buf(line, sizeof(line));
            return 0;
        }
    }
    wipe_buf(line, sizeof(line));
    return 1;
}

static int run_self_test(void) {
    uint8_t pw[WX_KEY_SIZE];
    uint8_t page1[WX_PAGE_SIZE];
    uint8_t enc_key[WX_KEY_SIZE];
    uint8_t mac_salt[WX_SALT_SIZE];
    uint8_t mac_key[WX_KEY_SIZE];

    for (size_t i = 0; i < WX_KEY_SIZE; i++) pw[i] = (uint8_t)(0xA0 + i);
    memset(page1, 0x5C, sizeof(page1));
    for (size_t i = 0; i < WX_SALT_SIZE; i++) {
        page1[i] = (uint8_t)(0x10 + i);
        mac_salt[i] = page1[i] ^ 0x3A;
    }

    if (CCKeyDerivationPBKDF(kCCPBKDF2, (const char *)pw, WX_KEY_SIZE, page1, WX_SALT_SIZE,
                             kCCPRFHmacAlgSHA512, WX_KDF_ITER, enc_key, WX_KEY_SIZE) != kCCSuccess) {
        return 1;
    }
    if (CCKeyDerivationPBKDF(kCCPBKDF2, (const char *)enc_key, WX_KEY_SIZE, mac_salt, WX_SALT_SIZE,
                             kCCPRFHmacAlgSHA512, 2, mac_key, WX_KEY_SIZE) != kCCSuccess) {
        return 1;
    }

    CCHmacContext ctx;
    CCHmacInit(&ctx, kCCHmacAlgSHA512, mac_key, WX_KEY_SIZE);
    CCHmacUpdate(&ctx, page1 + WX_SALT_SIZE, WX_PAGE_SIZE - WX_SALT_SIZE - WX_HMAC_SIZE);
    const uint8_t page_num_le[4] = {1, 0, 0, 0};
    CCHmacUpdate(&ctx, page_num_le, sizeof(page_num_le));
    CCHmacFinal(&ctx, page1 + (WX_PAGE_SIZE - WX_HMAC_SIZE));

    uint8_t out_enc[WX_KEY_SIZE];
    if (!verify_mac(enc_key, page1)) return 1;
    if (!derive_and_verify_password(pw, page1, out_enc)) return 1;
    if (memcmp(enc_key, out_enc, WX_KEY_SIZE) != 0) return 1;

    page1[100] ^= 0xFF;
    if (verify_mac(enc_key, page1)) return 1;

    const uint8_t img_key[16] = {
        '0', '1', '2', '3', '4', '5', '6', '7',
        '8', '9', 'a', 'b', 'c', 'd', 'e', 'f'
    };
    const uint8_t jpg_plain[16] = {0xFF, 0xD8, 0xFF, 0xE0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12};
    uint8_t jpg_enc[16];
    size_t moved = 0;
    if (CCCrypt(kCCEncrypt, kCCAlgorithmAES, kCCOptionECBMode, img_key, 16, NULL,
                jpg_plain, 16, jpg_enc, 16, &moved) != kCCSuccess || moved != 16) {
        return 1;
    }
    if (!verify_image_aes16(img_key, jpg_enc)) return 1;

    wipe_buf(pw, sizeof(pw));
    wipe_buf(enc_key, sizeof(enc_key));
    wipe_buf(mac_key, sizeof(mac_key));
    wipe_buf(out_enc, sizeof(out_enc));

    printf("WXKEY_ARM64_HELPER_OK\n");
    return 0;
}

int main(int argc, char **argv) {
    if (argc < 2) {
        fprintf(stderr, "usage: wxkey_crypto_helper <--self-test | verify-page1 | verify-img-aes>\n");
        return 2;
    }
    if (strcmp(argv[1], "--self-test") == 0) {
        return run_self_test();
    }
    if (strcmp(argv[1], "verify-page1") == 0) {
        return run_verify_page1();
    }
    if (strcmp(argv[1], "verify-img-aes") == 0) {
        return run_verify_img_aes();
    }
    fprintf(stderr, "unknown subcommand: %s\n", argv[1]);
    return 2;
}
