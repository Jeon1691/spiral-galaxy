/* SPDX-License-Identifier: GPL-2.0-only */
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <openssl/crypto.h>
#include <openssl/evp.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
#include "release-pub.h"

#define LIMIT (96u * 1024u * 1024u)
static uint32_t integer(const unsigned char *p) {
    return ((uint32_t)p[0]<<24)|((uint32_t)p[1]<<16)|((uint32_t)p[2]<<8)|p[3];
}
int main(int argc, char **argv) {
    const unsigned char magic[] = "SPGRFS01";
    unsigned char hdr[48], sig[64], buf[65536], digest[32];
    uint32_t generation, size, bytes, done=0;
    unsigned int got=0;
    int rc=1, outfd=-1, infd=-1, created=0;
    FILE *in=NULL, *out=NULL;
    EVP_PKEY *key=NULL;
    EVP_MD_CTX *sign=NULL, *hash=NULL;
    struct stat st;
    if (argc!=3) return 64;
    infd=open(argv[1],O_RDONLY|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK);
    if (infd<0 || fstat(infd,&st) || !S_ISREG(st.st_mode)) goto end;
    if (!(in=fdopen(infd,"rb"))) goto end;
    infd=-1;
    if (fread(hdr,1,sizeof hdr,in)!=sizeof hdr || memcmp(hdr,magic,8) ||
        fread(sig,1,sizeof sig,in)!=sizeof sig) goto end;
    generation=integer(hdr+8);
    size=integer(hdr+12);
    if (!generation || generation>999999999u || !size || size>LIMIT ||
        st.st_size!=(off_t)(sizeof hdr+sizeof sig+size)) goto end;
    if (!(key=EVP_PKEY_new_raw_public_key(EVP_PKEY_ED25519,NULL,release_pub,sizeof release_pub)) ||
        !(sign=EVP_MD_CTX_new()) || EVP_DigestVerifyInit(sign,NULL,NULL,NULL,key)!=1 ||
        EVP_DigestVerify(sign,sig,sizeof sig,hdr,sizeof hdr)!=1) goto end;
    if (!(hash=EVP_MD_CTX_new()) || EVP_DigestInit_ex(hash,EVP_sha256(),NULL)!=1) goto end;
    outfd=open(argv[2],O_WRONLY|O_CREAT|O_EXCL|O_CLOEXEC|O_NOFOLLOW,0600);
    if (outfd<0) goto end;
    created=1;
    if (!(out=fdopen(outfd,"wb"))) goto end;
    outfd=-1;
    while (done<size) {
        bytes=size-done>sizeof buf ? (uint32_t)sizeof buf : size-done;
        if (fread(buf,1,bytes,in)!=bytes || EVP_DigestUpdate(hash,buf,bytes)!=1 ||
            fwrite(buf,1,bytes,out)!=bytes) goto end;
        done+=bytes;
    }
    if (fgetc(in)!=EOF || ferror(in) || EVP_DigestFinal_ex(hash,digest,&got)!=1 ||
        got!=sizeof digest || CRYPTO_memcmp(digest,hdr+16,sizeof digest)) goto end;
    if (fclose(out)) { out=NULL; goto end; }
    out=NULL;
    printf("%" PRIu32 "\n",generation);
    rc=0;
end:
    if (out) fclose(out);
    if (in) fclose(in);
    if (outfd>=0) close(outfd);
    if (infd>=0) close(infd);
    if (rc && created) unlink(argv[2]);
    EVP_MD_CTX_free(hash);
    EVP_MD_CTX_free(sign);
    EVP_PKEY_free(key);
    return rc;
}
