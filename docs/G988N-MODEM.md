<!-- SPDX-License-Identifier: GPL-2.0-only -->
# SM-G988N internal SDX55M qualification

On 2026-12-28 KST a physical Galaxy S20 Ultra running SpiralGalaxy Linux
`6.18.0-spiral-g988n-r14c-usb3-otg` booted its internal modem into AMSS.
The modem answered control queries over QRTR. **The radio stayed offline
and the handset did not register on a network.** This experiment used the
handset's own modem and firmware. Software UE results from a simulated cell
measure a separate system.

## What was measured

| Layer | Observation |
| --- | --- |
| Boot | The BOOT-only update was verified by readback. Linux recognized the GICv3 MBI frame at `0x17a10000` with SPIs 864–895. PCIe2 remained disabled at boot. |
| Session | Enabling PCIe2 for the session exposed `0002:01:00.0` with IDs `17cb:0306` and subsystem `17cb:010c`. The earlier MSI-related SMMU fault did not recur in this run. |
| MHI | AMSS at 32.145 seconds of host uptime. The ports remained available for at least another 8 minutes 27 seconds, with four volatile synchronization events. |
| Control | 45 remote QRTR service instances. DMS, NAS, UIM and PDC responded. Platform and software configurations were selected, with neither change pending. |
| WWAN | `/dev/wwan0qmi0` appeared, but the QMUX version request received no matching reply. `mhi_hwip0` stayed down with zero packets in either direction. |

There was no physical USIM in the phone. UIM reported no answer to reset for
the first slot (card error 3). The observation does not establish why the
radio remained offline. The legacy and LTE band masks were zero. Extended
LTE and NR fields were absent, so their values are unknown.

During the original session the modem rejected an online request with
`DeviceNotReady` (52) and a low-power request with `InvalidTransition` (60).
There was no second online attempt. No calls, SMS or data sessions were
initiated. Cold restart of the complete modem session, suspend and resume,
long-term stability, and carrier operation remain unverified.

## Rechecking the control path

Use the [read-only status tool](../tools/g988n-modem/README.md) on a Linux
host with an already running modem and QRTR name service. A complete result
can report both an offline radio and an unregistered network. The tool
cannot request mode changes or start the modem. Its offline tests use
synthetic responses. The observations above came from earlier on-device
probes, before their queries were consolidated into this tool.

Only the interrupt setup persisted across reboot. The session used separate
board support, local firmware and a RAM-only synchronization client. No
images were written to USERDATA, modem or EFS partitions during this
experiment. No PDC selection or NV rewrite was performed. The public
tool does not contain those clients, firmware, partition copies, device
identifiers or raw logs.

## References

- [SDX55M Linux RFC for another board](https://lists.openwall.net/netdev/2026/12/11/59) and [SM8250 GICv3 proposal](https://lists.openwall.net/netdev/2026/12/11/63)
- libqmi [protocol errors](https://github.com/linux-mobile-broadband/libqmi/blob/main/src/libqmi-glib/qmi-errors.h) and [UIM card errors](https://github.com/linux-mobile-broadband/libqmi/blob/main/src/libqmi-glib/qmi-enums-uim.h)
