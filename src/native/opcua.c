/* The cryptography of OPC UA's security policy Basic256Sha256, over AWS-LC. Nothing is kept between
   calls. Keys come as PEM and certificates as DER. Failures are zero or negative. */
#include <stdint.h>
#include <string.h>

#include <openssl/bio.h>
#include <openssl/err.h>
#include <openssl/evp.h>
#include <openssl/hmac.h>
#include <openssl/mem.h>
#include <openssl/pem.h>
#include <openssl/rand.h>
#include <openssl/rsa.h>
#include <openssl/sha.h>
#include <openssl/x509v3.h>

static int no_passphrase(char *buf, int size, int rw, void *u) {
    (void)buf, (void)size, (void)rw, (void)u;
    return 0;
}

static EVP_PKEY *private_key(const uint8_t *pem, size_t len) {
    BIO *b = BIO_new_mem_buf(pem, (int)len);
    EVP_PKEY *k = b ? PEM_read_bio_PrivateKey(b, NULL, no_passphrase, NULL) : NULL;
    BIO_free(b);
    if (k && EVP_PKEY_id(k) != EVP_PKEY_RSA) EVP_PKEY_free(k), k = NULL;
    return k;
}

/* Servers may send their whole chain; the first certificate is theirs. */
static X509 *leaf(const uint8_t *der, size_t len) { return d2i_X509(NULL, &der, (long)len); }

static EVP_PKEY *public_key(const uint8_t *der, size_t len) {
    X509 *x = leaf(der, len);
    EVP_PKEY *k = x ? X509_get_pubkey(x) : NULL;
    X509_free(x);
    if (k && EVP_PKEY_id(k) != EVP_PKEY_RSA) EVP_PKEY_free(k), k = NULL;
    return k;
}

/* Bytes in the key of a certificate. */
int32_t aorta_ua_size(const uint8_t *der, size_t len) {
    EVP_PKEY *k = public_key(der, len);
    int n = k ? (int)EVP_PKEY_size(k) : -1;
    EVP_PKEY_free(k);
    ERR_clear_error();
    return n >= 256 && n <= 1024 ? n : -1;
}

/* SHA-256 of the certificate, by which people compare them. */
int32_t aorta_ua_fingerprint(const uint8_t *der, size_t len, uint8_t *out, size_t out_len) {
    X509 *x = leaf(der, len);
    unsigned n = 0;
    int ok = x && out_len == 32 && X509_digest(x, EVP_sha256(), out, &n);
    X509_free(x);
    ERR_clear_error();
    return ok;
}

/* SHA-1 of the certificate. The protocol uses it to say which one is meant, not to prove anything. */
int32_t aorta_ua_thumbprint(const uint8_t *der, size_t len, uint8_t *out, size_t out_len) {
    X509 *x = leaf(der, len);
    unsigned n = 0;
    int ok = x && out_len == 20 && X509_digest(x, EVP_sha1(), out, &n);
    X509_free(x);
    ERR_clear_error();
    return ok;
}

int64_t aorta_ua_sign(const uint8_t *pem, size_t pem_len, const uint8_t *data, size_t len, uint8_t *out, size_t cap) {
    EVP_PKEY *k = private_key(pem, pem_len);
    EVP_MD_CTX *c = EVP_MD_CTX_new();
    size_t n = cap;
    int ok = k && c && EVP_DigestSignInit(c, NULL, EVP_sha256(), NULL, k) && EVP_DigestSign(c, out, &n, data, len);
    EVP_MD_CTX_free(c);
    EVP_PKEY_free(k);
    ERR_clear_error();
    return ok ? (int64_t)n : -1;
}

int32_t aorta_ua_verify(const uint8_t *der, size_t der_len, const uint8_t *data, size_t len, const uint8_t *sig, size_t sig_len) {
    EVP_PKEY *k = public_key(der, der_len);
    EVP_MD_CTX *c = EVP_MD_CTX_new();
    int ok = k && c && EVP_DigestVerifyInit(c, NULL, EVP_sha256(), NULL, k) && EVP_DigestVerify(c, sig, sig_len, data, len) == 1;
    EVP_MD_CTX_free(c);
    EVP_PKEY_free(k);
    ERR_clear_error();
    return ok;
}

/* RSA-OAEP, block by block. */
static int64_t blocks(EVP_PKEY *k, int seal, const uint8_t *in, size_t len, uint8_t *out, size_t cap) {
    EVP_PKEY_CTX *c = k ? EVP_PKEY_CTX_new(k, NULL) : NULL;
    int ok = c && (seal ? EVP_PKEY_encrypt_init(c) : EVP_PKEY_decrypt_init(c)) && EVP_PKEY_CTX_set_rsa_padding(c, RSA_PKCS1_OAEP_PADDING);
    size_t size = k ? (size_t)EVP_PKEY_size(k) : 0, step = seal ? size - 42 : size, done = 0;
    if (!seal && ok) ok = len % size == 0;
    for (size_t at = 0; ok && at < len; at += step) {
        size_t take = len - at < step ? len - at : step, n = cap - done;
        ok = n >= size && (seal ? EVP_PKEY_encrypt(c, out + done, &n, in + at, take) : EVP_PKEY_decrypt(c, out + done, &n, in + at, take));
        if (ok) done += n;
    }
    EVP_PKEY_CTX_free(c);
    EVP_PKEY_free(k);
    ERR_clear_error();
    return ok ? (int64_t)done : -1;
}

int64_t aorta_ua_seal(const uint8_t *der, size_t der_len, const uint8_t *in, size_t len, uint8_t *out, size_t cap) {
    return blocks(public_key(der, der_len), 1, in, len, out, cap);
}

int64_t aorta_ua_unseal(const uint8_t *pem, size_t pem_len, const uint8_t *in, size_t len, uint8_t *out, size_t cap) {
    return blocks(private_key(pem, pem_len), 0, in, len, out, cap);
}

/* P_SHA256 from TLS: A(1) = HMAC(seed), and each block is HMAC(A(i) + seed). */
int32_t aorta_ua_derive(const uint8_t *secret, size_t secret_len, const uint8_t *seed, size_t seed_len, uint8_t *out, size_t len) {
    uint8_t a[32 + 256], block[32];
    unsigned n;
    if (seed_len > 256 || !HMAC(EVP_sha256(), secret, secret_len, seed, seed_len, a, &n)) return 0;
    memcpy(a + 32, seed, seed_len);
    for (size_t at = 0; at < len; at += 32) {
        if (!HMAC(EVP_sha256(), secret, secret_len, a, 32 + seed_len, block, &n)) return 0;
        memcpy(out + at, block, len - at < 32 ? len - at : 32);
        if (!HMAC(EVP_sha256(), secret, secret_len, a, 32, block, &n)) return 0;
        memcpy(a, block, 32);
    }
    OPENSSL_cleanse(a, sizeof a);
    OPENSSL_cleanse(block, sizeof block);
    return 1;
}

int32_t aorta_ua_mac(const uint8_t *key, size_t key_len, const uint8_t *data, size_t len, uint8_t *out, size_t out_len) {
    unsigned n;
    return out_len == 32 && HMAC(EVP_sha256(), key, key_len, data, len, out, &n) != NULL;
}

/* Compares in constant time. */
int32_t aorta_ua_same(const uint8_t *a, size_t a_len, const uint8_t *b, size_t b_len) {
    return a_len == b_len && CRYPTO_memcmp(a, b, a_len) == 0;
}

/* AES-256-CBC without padding, which the protocol does by itself. */
int32_t aorta_ua_cipher(int32_t seal, const uint8_t *key, size_t key_len, const uint8_t *iv, size_t iv_len, const uint8_t *in, size_t len,
                        uint8_t *out, size_t out_len) {
    if (key_len != 32 || iv_len != 16 || len % 16 || out_len != len || len > 1 << 30) return 0;
    EVP_CIPHER_CTX *c = EVP_CIPHER_CTX_new();
    int n = 0, m = 0;
    int ok = c && EVP_CipherInit_ex(c, EVP_aes_256_cbc(), NULL, key, iv, seal) && EVP_CIPHER_CTX_set_padding(c, 0) &&
             EVP_CipherUpdate(c, out, &n, in, (int)len) && EVP_CipherFinal_ex(c, out + n, &m);
    EVP_CIPHER_CTX_free(c);
    ERR_clear_error();
    return ok;
}

int32_t aorta_ua_random(uint8_t *out, size_t len) { return RAND_bytes(out, len); }

/* The DER form of the first certificate in a PEM file, if it goes with the key. */
int64_t aorta_ua_own(const uint8_t *cert, size_t cert_len, const uint8_t *key, size_t key_len, uint8_t *out, size_t cap) {
    BIO *b = BIO_new_mem_buf(cert, (int)cert_len);
    X509 *x = b ? PEM_read_bio_X509(b, NULL, NULL, NULL) : NULL;
    EVP_PKEY *k = private_key(key, key_len);
    int n = x && k && X509_check_private_key(x, k) ? i2d_X509(x, NULL) : -1;
    if (n > 0 && (size_t)n <= cap) i2d_X509(x, &out);
    else n = -1;
    EVP_PKEY_free(k);
    X509_free(x);
    BIO_free(b);
    ERR_clear_error();
    return n;
}

static int extend(X509 *x, int nid, const char *value) {
    X509V3_CTX c;
    X509V3_set_ctx(&c, x, x, NULL, NULL, 0);
    X509_EXTENSION *e = X509V3_EXT_nconf_nid(NULL, &c, nid, (char *)value);
    int ok = e && X509_add_ext(x, e, -1);
    X509_EXTENSION_free(e);
    return ok;
}

/* Makes a key and a certificate for it, as one PEM text: the key first. `uri` names this program and
   has to be the one it gives the server later. */
int64_t aorta_ua_make(const uint8_t *uri, size_t uri_len, uint8_t *out, size_t cap) {
    char san[300] = "URI:";
    if (uri_len > 250) return -1;
    memcpy(san + 4, uri, uri_len);
    san[4 + uri_len] = 0;
    EVP_PKEY *k = NULL;
    EVP_PKEY_CTX *g = EVP_PKEY_CTX_new_id(EVP_PKEY_RSA, NULL);
    X509 *x = X509_new();
    BIO *b = BIO_new(BIO_s_mem());
    uint8_t serial[8];
    int ok = g && x && b && EVP_PKEY_keygen_init(g) && EVP_PKEY_CTX_set_rsa_keygen_bits(g, 2048) && EVP_PKEY_keygen(g, &k) && RAND_bytes(serial, 8);
    BIGNUM *bn = NULL;
    if (ok) {
        serial[0] = (serial[0] & 0x7f) | 1;
        X509_NAME *who = X509_get_subject_name(x);
        ok = (bn = BN_bin2bn(serial, 8, NULL)) && BN_to_ASN1_INTEGER(bn, X509_get_serialNumber(x)) && X509_set_version(x, 2) &&
             X509_gmtime_adj(X509_getm_notBefore(x), -86400) && X509_time_adj_ex(X509_getm_notAfter(x), 365 * 20, 0, NULL) &&
             X509_NAME_add_entry_by_txt(who, "CN", MBSTRING_ASC, (const uint8_t *)"aorta", -1, -1, 0) &&
             X509_NAME_add_entry_by_txt(who, "O", MBSTRING_ASC, (const uint8_t *)"aorta IoT gateway", -1, -1, 0) &&
             X509_set_issuer_name(x, who) && X509_set_pubkey(x, k) && extend(x, NID_basic_constraints, "critical,CA:FALSE") &&
             extend(x, NID_key_usage, "critical,digitalSignature,nonRepudiation,keyEncipherment,dataEncipherment") &&
             extend(x, NID_ext_key_usage, "clientAuth,serverAuth") && extend(x, NID_subject_alt_name, san) &&
             extend(x, NID_subject_key_identifier, "hash") && X509_sign(x, k, EVP_sha256()) &&
             PEM_write_bio_PKCS8PrivateKey(b, k, NULL, NULL, 0, NULL, NULL) && PEM_write_bio_X509(b, x);
    }
    const uint8_t *text = NULL;
    size_t n = 0;
    ok = ok && BIO_mem_contents(b, &text, &n) && n <= cap;
    if (ok) memcpy(out, text, n);
    BN_free(bn);
    BIO_free(b);
    X509_free(x);
    EVP_PKEY_CTX_free(g);
    EVP_PKEY_free(k);
    ERR_clear_error();
    return ok ? (int64_t)n : -1;
}
