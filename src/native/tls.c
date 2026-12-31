/* TLS for aorta: a thin layer over AWS-LC that never touches a socket.
 *
 * Ciphertext goes in with aorta_tls_feed and comes out with aorta_tls_take; plaintext goes in with
 * aorta_tls_write and comes out with aorta_tls_read. The handshake happens along the way. Blood owns
 * every handle and frees it once. Nothing here keeps a caller's pointer, prints, or reads files.
 */
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include <openssl/bio.h>
#include <openssl/err.h>
#include <openssl/evp.h>
#include <openssl/pem.h>
#include <openssl/ssl.h>
#include <openssl/x509v3.h>

static void say(uint8_t *err, size_t len, const char *what) {
    if (len == 0) return;
    unsigned long code = ERR_peek_last_error();
    const char *why = code ? ERR_reason_error_string(code) : NULL;
    if (why) snprintf((char *)err, len, "%s (%s)", what, why);
    else snprintf((char *)err, len, "%s", what);
}

static X509 *next_cert(BIO *b) { return PEM_read_bio_X509(b, NULL, NULL, NULL); }

/* The first certificate is ours, and the rest are its chain. */
static int use_chain(SSL_CTX *ctx, const uint8_t *pem, size_t len) {
    BIO *b = BIO_new_mem_buf(pem, (int)len);
    if (!b) return 0;
    X509 *leaf = next_cert(b);
    int ok = leaf && SSL_CTX_use_certificate(ctx, leaf);
    X509_free(leaf);
    X509 *more;
    while (ok && (more = next_cert(b))) {
        ok = SSL_CTX_add0_chain_cert(ctx, more);
        if (!ok) X509_free(more);
    }
    BIO_free(b);
    return ok;
}

static int no_passphrase(char *buf, int size, int rw, void *u) {
    (void)buf, (void)size, (void)rw, (void)u;
    return 0;
}

static int use_key(SSL_CTX *ctx, const uint8_t *pem, size_t len) {
    BIO *b = BIO_new_mem_buf(pem, (int)len);
    if (!b) return 0;
    EVP_PKEY *key = PEM_read_bio_PrivateKey(b, NULL, no_passphrase, NULL);
    int ok = key && SSL_CTX_use_PrivateKey(ctx, key);
    EVP_PKEY_free(key);
    BIO_free(b);
    return ok;
}

/* How many certificates of the file were taken as roots. */
static int trust(SSL_CTX *ctx, const uint8_t *pem, size_t len, int name_them) {
    BIO *b = BIO_new_mem_buf(pem, (int)len);
    if (!b) return 0;
    X509 *ca;
    int n = 0;
    while ((ca = next_cert(b))) {
        if (X509_STORE_add_cert(SSL_CTX_get_cert_store(ctx), ca)) {
            n++;
            if (name_them) SSL_CTX_add_client_CA(ctx, ca);
        }
        X509_free(ca);
    }
    BIO_free(b);
    return n;
}

/* `ca` is what the other side's certificate has to lead to. A server without one does not ask for
 * certificates; a client without one is refused. Answers NULL and fills `err` on failure. */
void *aorta_tls_ctx(int32_t server, const uint8_t *cert, size_t cert_len, const uint8_t *key, size_t key_len,
                    const uint8_t *ca, size_t ca_len, uint8_t *err, size_t err_len) {
    ERR_clear_error();
    if (cert_len > INT_MAX || key_len > INT_MAX || ca_len > INT_MAX) { say(err, err_len, "the file is too large"); return NULL; }
    SSL_CTX *ctx = SSL_CTX_new(server ? TLS_server_method() : TLS_client_method());
    if (!ctx) { say(err, err_len, "cannot set up TLS"); return NULL; }
    SSL_CTX_set_min_proto_version(ctx, TLS1_2_VERSION);
    SSL_CTX_set_mode(ctx, SSL_MODE_RELEASE_BUFFERS | SSL_MODE_ACCEPT_MOVING_WRITE_BUFFER);
    const char *bad = NULL;
    if (cert_len && !use_chain(ctx, cert, cert_len)) bad = "cannot use the certificate";
    else if (cert_len && !use_key(ctx, key, key_len)) bad = "cannot use the private key; it must be PEM without a passphrase";
    else if (cert_len && !SSL_CTX_check_private_key(ctx)) bad = "the private key does not belong to the certificate";
    else if (server && !cert_len) bad = "a server needs a certificate";
    else if (ca_len && trust(ctx, ca, ca_len, server) == 0) bad = "there is no certificate in the CA file";
    else if (!server && !ca_len) bad = "there are no certificate authorities to trust";
    if (bad) { say(err, err_len, bad); SSL_CTX_free(ctx); ERR_clear_error(); return NULL; }
    /* Reading past the last certificate leaves a harmless error behind. */
    ERR_clear_error();
    if (server) {
        static const uint8_t id[] = "aorta";
        SSL_CTX_set_session_id_context(ctx, id, sizeof id - 1);
        if (ca_len) SSL_CTX_set_verify(ctx, SSL_VERIFY_PEER | SSL_VERIFY_FAIL_IF_NO_PEER_CERT, NULL);
    } else {
        SSL_CTX_set_verify(ctx, SSL_VERIFY_PEER, NULL);
    }
    return ctx;
}

void aorta_tls_ctx_free(void *ctx) { SSL_CTX_free(ctx); }

/* `host` is the name to check the server's certificate against. A server passes none. */
void *aorta_tls_conn(void *ctx, int32_t server, const uint8_t *host, size_t host_len) {
    ERR_clear_error();
    char name[256];
    if (host_len >= sizeof name || (!server && host_len == 0)) return NULL;
    memcpy(name, host, host_len);
    name[host_len] = 0;
    if (strlen(name) != host_len) return NULL;
    SSL *s = SSL_new(ctx);
    BIO *in = BIO_new(BIO_s_mem()), *out = BIO_new(BIO_s_mem());
    if (!s || !in || !out) { BIO_free(in); BIO_free(out); SSL_free(s); return NULL; }
    BIO_set_mem_eof_return(in, -1);
    BIO_set_mem_eof_return(out, -1);
    SSL_set_bio(s, in, out);
    if (server) {
        SSL_set_accept_state(s);
        return s;
    }
    SSL_set_connect_state(s);
    X509_VERIFY_PARAM *p = SSL_get0_param(s);
    int ip = X509_VERIFY_PARAM_set1_ip_asc(p, name);
    ERR_clear_error();
    if (!ip) {
        X509_VERIFY_PARAM_set_hostflags(p, X509_CHECK_FLAG_NO_PARTIAL_WILDCARDS);
        if (!X509_VERIFY_PARAM_set1_host(p, name, host_len) || !SSL_set_tlsext_host_name(s, name)) { SSL_free(s); return NULL; }
    }
    SSL_do_handshake(s); /* queues the first flight */
    ERR_clear_error();
    return s;
}

void aorta_tls_conn_free(void *s) { SSL_free(s); }

int32_t aorta_tls_ready(void *s) { return SSL_is_init_finished(s); }

int32_t aorta_tls_feed(void *s, const uint8_t *data, size_t len) {
    if (len == 0) return 1;
    return len <= INT_MAX && BIO_write(SSL_get_rbio(s), data, (int)len) == (int)len;
}

/* Bytes read, 0 when more ciphertext is needed, -1 at a clean end and -2 on failure. */
int64_t aorta_tls_read(void *s, uint8_t *out, size_t len) {
    ERR_clear_error();
    int n = SSL_read(s, out, len > INT_MAX ? INT_MAX : (int)len);
    if (n > 0) return n;
    int e = SSL_get_error(s, n);
    if (e == SSL_ERROR_WANT_READ || e == SSL_ERROR_WANT_WRITE) return 0;
    return e == SSL_ERROR_ZERO_RETURN ? -1 : -2;
}

/* Takes all of `data`, or nothing. Only call it once the connection is ready. */
int32_t aorta_tls_write(void *s, const uint8_t *data, size_t len) {
    ERR_clear_error();
    while (len > 0) {
        int part = len > (1 << 20) ? 1 << 20 : (int)len;
        if (SSL_write(s, data, part) != part) return 0;
        data += part;
        len -= part;
    }
    return 1;
}

int64_t aorta_tls_take(void *s, uint8_t *out, size_t len) {
    int n = BIO_read(SSL_get_wbio(s), out, len > INT_MAX ? INT_MAX : (int)len);
    return n > 0 ? n : 0;
}

void aorta_tls_goodbye(void *s) {
    if (SSL_is_init_finished(s)) SSL_shutdown(s);
    ERR_clear_error();
}

/* What went wrong, in words, right after a failed read. */
void aorta_tls_why(void *s, uint8_t *err, size_t len) {
    long v = SSL_get_verify_result(s);
    if (v != X509_V_OK && len) snprintf((char *)err, len, "certificate problem: %s", X509_verify_cert_error_string(v));
    else say(err, len, "TLS failed");
    ERR_clear_error();
}

/* The common name of the client's certificate, or nothing. */
int64_t aorta_tls_peer_name(void *s, uint8_t *out, size_t len) {
    X509 *c = SSL_get_peer_certificate(s);
    if (!c) return 0;
    int n = len <= INT_MAX ? X509_NAME_get_text_by_NID(X509_get_subject_name(c), NID_commonName, (char *)out, (int)len) : -1;
    X509_free(c);
    return n > 0 ? n : 0;
}

/* PBKDF2-HMAC-SHA256, for stored passwords. */
int32_t aorta_tls_pbkdf2(const uint8_t *word, size_t word_len, const uint8_t *salt, size_t salt_len, uint32_t rounds,
                         uint8_t *out, size_t out_len) {
    return PKCS5_PBKDF2_HMAC((const char *)word, word_len, salt, salt_len, rounds, EVP_sha256(), out_len, out);
}
