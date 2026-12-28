<!-- SPDX-License-Identifier: GPL-2.0-only -->
# SM-G988N modem status

This Linux tool reads a local QRTR service snapshot and queries an already running
modem. It needs a kernel with `AF_QIPCRTR`, a running QRTR name service and
permission to use QRTR sockets. It does not boot the modem, change operating
mode, request network registration or open a data connection.

From the repository root, build and run on the Linux system hosting the modem.

```sh
cc -std=c11 -O2 -Wall -Wextra -Werror tools/g988n-modem/status.c -o modem-status
./modem-status
```

The tool takes no arguments. It requires one unambiguous remote endpoint for
each service on the same QRTR node. It reports the number of remote service
announcements and these fields only.

| Query | Reported information |
| --- | --- |
| DMS Get Operating Mode | Operating mode |
| NAS Get Serving System | Registration state |
| UIM Get Card Status | First slot absent, present or in error |
| PDC Get Selected Config, platform and software | Presence of active and pending configuration IDs |

Replies can contain sensitive data. The tool prints fixed labels for states and
flags, discards identifiers, and clears its input buffers. It creates no files.
For PDC, both a successful response and the matching token-bearing indication
are required. A negative flag means the corresponding ID was absent from that
indication.

| Exit | Meaning |
| --- | --- |
| 0 | Complete snapshot, including valid offline, unregistered or card-error states |
| 1 | Missing or ambiguous services, timeout, malformed reply or QMI failure |
| 2 | Invalid invocation or socket I/O failure |

A successful snapshot does not establish cellular connectivity. On failure,
stdout stays empty and stderr identifies the failed step.

## Offline checks

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p test_g988n_modem.py -v
```

The tests use synthetic messages without opening a modem socket. On Linux
they also build the CLI and check rejection of arguments.
