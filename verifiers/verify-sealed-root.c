/* SPDX-License-Identifier: GPL-2.0-only */
#define _FILE_OFFSET_BITS 64
#include <fcntl.h>
#include <linux/fs.h>
#include <openssl/crypto.h>
#include <openssl/evp.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
#include "release-pub.h"
#define ROOT_BYTES (768ULL*1024*1024)
#define MIN_SPAN (ROOT_BYTES+4096)
#define PROGRESS_STEP (64ULL*1024*1024)
static uint32_t number(const unsigned char *p)
{
    return (uint32_t)p[0]<<24 | (uint32_t)p[1]<<16 | (uint32_t)p[2]<<8 | p[3];
}
static uint64_t now_ms(void)
{
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) return 0;
    return (uint64_t)ts.tv_sec * 1000ULL + (uint64_t)(ts.tv_nsec / 1000000L);
}
static int read_exact(int fd, void *buf, size_t n, off_t offset)
{
    size_t got=0;
    while (got<n) {
        ssize_t r=pread(fd,(char *)buf+got,n-got,offset+(off_t)got);
        if(r<=0) return 0;
        got+=(size_t)r;
    }
    return 1;
}
int main(int argc, char **argv)
{
    struct stat st;
    int fd=-1;
    int rc=1;
    int ro=0;
    uint64_t extent=0;
    uint64_t t0;
    uint64_t dt;
    unsigned char hdr[48];
    unsigned char sig[64];
    unsigned char digest[32];
    static unsigned char buf[1024*1024];
    unsigned int digest_len=0;
    EVP_PKEY *key=NULL;
    EVP_MD_CTX *ctx=NULL;
    if(argc!=2) return 64;
    fd=open(argv[1],O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK);
    if(fd<0 || fstat(fd,&st) || !S_ISBLK(st.st_mode) ||
       ioctl(fd,BLKROGET,&ro) || ro!=1 ||
       ioctl(fd,BLKGETSIZE64,&extent) || extent<MIN_SPAN)goto done;
    if(!read_exact(fd,hdr,sizeof hdr,(off_t)ROOT_BYTES) ||
       !read_exact(fd,sig,sizeof sig,(off_t)(ROOT_BYTES+sizeof hdr)) ||
       memcmp(hdr,"SPGROOT1",8) || number(hdr+8)!=1 || number(hdr+12)!=ROOT_BYTES)goto done;
    key=EVP_PKEY_new_raw_public_key(EVP_PKEY_ED25519,NULL,release_pub,sizeof release_pub);
    ctx=EVP_MD_CTX_new();
    if(!key || !ctx || EVP_DigestVerifyInit(ctx,NULL,NULL,NULL,key)!=1 ||
       EVP_DigestVerify(ctx,sig,sizeof sig,hdr,sizeof hdr)!=1)goto done;
    if(EVP_MD_CTX_reset(ctx)!=1 || EVP_DigestInit_ex(ctx,EVP_sha256(),NULL)!=1)goto done;
    t0=now_ms();
    fprintf(stderr,"SPIRAL_VERIFY_ROOT_START 768 MiB\n");
    for(uint64_t off=0;off<ROOT_BYTES;off+=sizeof buf) {
        if(!read_exact(fd,buf,sizeof buf,(off_t)off) ||
           EVP_DigestUpdate(ctx,buf,sizeof buf)!=1)goto done;
        uint64_t done_bytes=off+sizeof buf;
        if((done_bytes % PROGRESS_STEP)==0) {
            (void)posix_fadvise(fd,(off_t)(done_bytes-PROGRESS_STEP),(off_t)PROGRESS_STEP,POSIX_FADV_DONTNEED);
            dt=now_ms()-t0;
            fprintf(stderr,"SPIRAL_VERIFY_ROOT %llu/768 MiB (%llu.%01llus)\n",
                    done_bytes / (1024ULL * 1024),
                    dt / 1000ULL,
                    (dt % 1000ULL) / 100ULL);
        }
    }
    if(EVP_DigestFinal_ex(ctx,digest,&digest_len)!=1 || digest_len!=sizeof digest ||
       CRYPTO_memcmp(digest,hdr+16,sizeof digest))goto done;
    dt=now_ms()-t0;
    fprintf(stderr,"SPIRAL_VERIFY_ROOT_OK elapsed_ms=%llu\n",(unsigned long long)dt);
    puts("SEALED_ROOT_HASH_AND_SIGNATURE_OK");
    rc=0;
done:
    EVP_MD_CTX_free(ctx);
    EVP_PKEY_free(key);
    if(fd>=0)close(fd);
    return rc;
}
