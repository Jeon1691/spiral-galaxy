// SPDX-License-Identifier: GPL-2.0-only
// Read-only QMI status over Linux QRTR. No device setup or radio changes.
#define _GNU_SOURCE
#include <endian.h>
#include <linux/qrtr.h>
#include <poll.h>
#include <stdio.h>
#include <sys/socket.h>
#include <unistd.h>

#include "wire.h"

enum result { OK, INCOMPLETE, IO_ERROR };

static enum result send_request(int fd, const struct sockaddr_qrtr *peer,
                                const void *data, size_t len)
{
    ssize_t n = sendto(fd, data, len, 0, (const struct sockaddr *)peer, sizeof(*peer));
    return n == (ssize_t)len ? OK : IO_ERROR;
}

// Check truncation on the received message before parsing its declared length.
static enum result receive(int fd, const struct sockaddr_qrtr *peer, void *buf, size_t *len)
{
    struct pollfd p = {.fd = fd, .events = POLLIN};
    int ready = poll(&p, 1, 3200);
    if (!ready)
        return INCOMPLETE;
    if (ready < 0 || !(p.revents & POLLIN))
        return IO_ERROR;

    struct sockaddr_qrtr from = {0};
    struct iovec iov = {.iov_base = buf, .iov_len = *len};
    struct msghdr msg = {
        .msg_name = &from, .msg_namelen = sizeof(from),
        .msg_iov = &iov, .msg_iovlen = 1
    };
    ssize_t n = recvmsg(fd, &msg, MSG_DONTWAIT);
    if (n < 0)
        return IO_ERROR;
    if ((msg.msg_flags & MSG_TRUNC) || msg.msg_namelen != sizeof(from) ||
        from.sq_family != AF_QIPCRTR ||
        from.sq_node != peer->sq_node || from.sq_port != peer->sq_port)
        return INCOMPLETE;
    *len = (size_t)n;
    return OK;
}

static enum result discover(int fd, struct directory *d)
{
    struct sockaddr_qrtr ns = {0};
    socklen_t len = sizeof(ns);
    if (getsockname(fd, (struct sockaddr *)&ns, &len) || len != sizeof(ns))
        return IO_ERROR;
    ns.sq_port = QRTR_PORT_CTRL;
    struct qrtr_ctrl_pkt pkt = {.cmd = htole32(QRTR_TYPE_NEW_LOOKUP)};
    if (send_request(fd, &ns, &pkt, sizeof(pkt)))
        return IO_ERROR;

    for (int i = 0; i < 512; ++i) {
        size_t n = sizeof(pkt);
        enum result r = receive(fd, &ns, &pkt, &n);
        if (r != OK)
            return r;
        if (n != sizeof(pkt) || le32toh(pkt.cmd) != QRTR_TYPE_NEW_SERVER)
            return INCOMPLETE;
        uint32_t id = le32toh(pkt.server.service);
        uint32_t node = le32toh(pkt.server.node);
        uint32_t port = le32toh(pkt.server.port);
        if (!id && !node && !port && !pkt.server.instance)
            return complete(d) ? OK : INCOMPLETE;
        if (node != ns.sq_node && !add_server(d, id, node, port))
            return INCOMPLETE;
    }
    return INCOMPLETE;
}

static enum result get_status(int fd, const struct directory *d, enum query q, struct answer *a)
{
    struct sockaddr_qrtr peer = {
        .sq_family = AF_QIPCRTR, .sq_node = d->node, .sq_port = d->port[q]
    };
    uint8_t req[21];
    size_t size = request(q, req);
    if (send_request(fd, &peer, req, size))
        return IO_ERROR;

    // PDC returns an acknowledgement and a token-matched indication in either order.
    for (int i = 0; i < 2; ++i) {
        uint8_t buf[8192];
        size_t n = sizeof(buf);
        enum result r = receive(fd, &peer, buf, &n);
        enum progress state = r == OK ? consume(q, a, buf, n) : INVALID;
        explicit_bzero(buf, sizeof(buf));
        if (r != OK)
            return r;
        if (state != MORE)
            return state == READY ? OK : INCOMPLETE;
    }
    return INCOMPLETE;
}

int main(int argc, char **argv)
{
    if (argc != 1) {
        fprintf(stderr, "Usage: %s\n", argv[0]);
        return IO_ERROR;
    }
    struct directory d = {0};
    struct answer answers[QUERY_COUNT] = {0};
    for (int step = -1; step < QUERY_COUNT; ++step) {
        int fd = socket(AF_QIPCRTR, SOCK_DGRAM | SOCK_CLOEXEC, 0);
        if (fd < 0) {
            perror("QRTR socket");
            return IO_ERROR;
        }
        enum result r = step < 0 ? discover(fd, &d) :
            get_status(fd, &d, (enum query)step, &answers[step]);
        close(fd);
        if (r != OK) {
            fprintf(stderr, "%s: %s\n", step < 0 ? "QRTR lookup" : queries[step].label,
                    r == IO_ERROR ? "I/O error" : "missing, ambiguous or invalid response");
            return r;
        }
    }
    printf("QRTR remote_services=%u\n", d.count);
    for (int i = 0; i < QUERY_COUNT; ++i)
        printf("%s: %s\n", queries[i].label, answers[i].state);
    return OK;
}
