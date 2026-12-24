# SM-G955N charging triage — 2026-12-20 KST

Decision: HOLD_NO_WRITE. Keep the live RAM diagnostic boot. No flash, reboot,
PMIC programming, or relaxation of install gates.

- At 11:26 KST, three host-key-verified Wi-Fi samples returned Debian 12,
  aarch64, RAM_ONLY, capacity 26%, battery status Unknown, wired online 1,
  wired status Discharging and wireless online 0. The 11:34 recheck matched.
- The phone reports its USB gadget configured, but the Mac does not expose
  the diagnostic serial port. The USB Emulation Device visible on the dock
  identifies as JetKVM, not this phone. Device-side gadget status isn't proof
  of a current Mac-side data path.
- In the staged R16 source, g955n-max77865-input.c reads and reports the
  charger controller's input and status. It does not program the controller
  to charge. The kernel build log includes this driver. These observations
  cannot distinguish missing Linux charge setup from a battery, input path,
  or power-delivery fault. Stable integer capacity is not charging proof.

Next non-flashing check: use an available known-good Qi pad, with the USB
cable unplugged and Wi-Fi diagnostics left running. Record wireless online,
wireless status and capacity at the start and after 15–20 minutes. Any rise
would confirm charging in that configuration, not validate wired charging;
no rise does not by itself prove a battery fault. Stop if the phone becomes
unusually hot or shows damage such as battery swelling. For USB data, test
directly on the Mac, without the dock, and verify an actual diagnostic port.
Proceed only after the documented wired power and USB gates pass and a
device-specific BOOT/USERDATA bundle has been independently verified.
