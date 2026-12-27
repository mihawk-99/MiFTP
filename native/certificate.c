// SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
// SPDX-License-Identifier: GPL-3.0-only

#include <openssl/ssl.h>
#include <openssl/x509.h>
#include <stdint.h>
#include <stdio.h>
#include <time.h>

// Only expose fixed-format fields from an authenticated control session.
// An arbitrary certificate subject must never inject lines into the log.
int32_t miftp_certificate_summary(SSL *ssl, char *out, uint64_t cap)
{
    if (!ssl || SSL_get_verify_result(ssl) != X509_V_OK || cap < 200) return 0;
    X509 *peer = SSL_get0_peer_certificate(ssl);
    struct tm expiry;
    unsigned char digest[EVP_MAX_MD_SIZE];
    unsigned int n;
    if (!peer || !ASN1_TIME_to_tm(X509_get0_notAfter(peer), &expiry) ||
        !X509_digest(peer, EVP_sha256(), digest, &n) || n != 32) return 0;
    int used = snprintf(out, cap, "%s   ·   %s   ·   %04d-%02d-%02d %02d:%02d UTC\nSHA-256   ",
                        SSL_get_version(ssl), SSL_get_cipher_name(ssl),
                        expiry.tm_year + 1900, expiry.tm_mon + 1, expiry.tm_mday,
                        expiry.tm_hour, expiry.tm_min);
    if (used < 0 || (uint64_t)used + 2*n >= cap) return 0;
    for (unsigned int i = 0; i < n; ++i) {
        snprintf(out + used, 3, "%02X", digest[i]);
        used += 2;
    }
    return used;
}

int32_t miftp_certificate_error(int64_t reason, char *out, uint64_t cap)
{
    const char *message = X509_verify_cert_error_string(reason);
    if (!message) return 0;
    int length = snprintf(out, cap, "%s", message);
    return length > 0 && (uint64_t)length < cap ? length : 0;
}
