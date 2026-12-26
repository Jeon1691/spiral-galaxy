/* SPDX-License-Identifier: GPL-2.0-only */
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <unistd.h>
int main(int argc,char **argv) {
    if (argc!=3 || (strcmp(argv[1],"enable") && strcmp(argv[1],"disable")))return 64;
    const char *dev = argv[2];
    if (strncmp(dev,"/dev/sd",7) && strncmp(dev,"/dev/mmcblk",11) && strncmp(dev,"/dev/nvme",9))return 64;
    int op=!strcmp(argv[1],"enable") ? _IO(0xb7,0x30) : _IO(0xb7,0x31);
    int fd=open(dev,O_RDONLY|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK);
    if(fd<0)return 65;
    struct stat st;
    int rc=1;
    if(!fstat(fd,&st) && S_ISBLK(st.st_mode) && !ioctl(fd,op))rc=0;
    close(fd);
    if(rc)fputs("Audited USERDATA write guard rejected activation.\n",stderr);
    return rc;
}
