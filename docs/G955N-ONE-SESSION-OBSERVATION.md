# SM-G955N Debian: one-session preflight and post-boot evidence

## 1. Read-only preflight on the MacBook

Run `python3 tools/g955n-install-observe.py --interface en0` with the existing R16 diagnostics connected over USB and Wi-Fi. Use the actual Mac Wi-Fi interface if different. The tool calls only the existing diagnostic Wi-Fi `status`, `power`, `usb-state`, and USB `userdata-audit` commands. It does not flash, issue reboot commands, send secrets or write to the phone. The existing audit helper refreshes its pinned host key on the Mac from the physically attached diagnostic USB port; there is no remote trust-on-first-use fallback.

A pass requires three observations in order, at least 10 seconds apart, of pinned Wi-Fi SSH, configured/idle USB, both battery and wired status reporting exactly `Charging`, wired input online, valid capacity ≥50%, and no drop between readings. The 50% floor is the project’s conservative threshold, not a vendor guarantee. It also requires a fresh exact read-only/no-mount USERDATA audit and the existing stock PIT and archived recovery/trial checksum checks. Unknown, missing or duplicate fields, absent USB, wrong geometry and command failures stop the session. An earlier pass does not authorize a later write.

The pass marker is **READONLY_PREFLIGHT_PASS_NOT_INSTALL_AUTHORIZATION**. It does **not** attest to the final install image or authorize using the archived trial artifact as an install payload. Immediately before any separately authorized write, recheck the current connection and the exact device target, and verify the actual approved BOOT/USERDATA artifacts against their signed manifest and a previously trusted signer. Record the SHA-256 of each exact file, signature result and public-key fingerprint, plus firmware/PIT identity and the time of verification. Do not log PSKs, private keys, password material, credential-bearing manifest contents or full network identifiers. Missing or mismatched signature, mismatched manifest, uncertain target, loss of charging or communication, or a device-state change means stop and rerun preflight. Do not retry blindly after a partial write.

The first device observation for this tool returned `HOLD_NO_WRITE: Battery status is not Charging`. This is not proof of a charger failure.

## 2. Post-boot stage log (not automated by the preflight)

Record these rows separately, with time in UTC, kernel/BOOT release identifier, signal source, observed values and pass/fail. Use only supported diagnostics and host-key-verified SSH. R16 `RAM_ONLY` proves a diagnostic boot only; R21's VM loopback health does not prove a hardware service. There is no generic SSH shell fallback in this procedure.

| Stage | Required evidence before marking it passed |
|---|---|
| B1 initial | Device reports Debian running from the approved persisted root and its persistent state mounted; capture actual kernel boot ID and persistent boot counter. Using the already trusted device SSH host key and the intended LAN interface, prove SSH works without USB credential injection. Check the app’s health response on its intended interface and log the expected service/user identity if the supported health path reports it. Capture the read-back digest of the preinstalled harmless state fixture and expected package/profile revision, not credentials. |
| B2 repeat boot | Distinct boot ID, counter increments exactly +1, same SSH key and persisted fixture revision, fresh SSH and health respond without USB reprovisioning. Observe cable disconnect/reconnect separately from the evidence of Wi-Fi-only autonomous recovery. |
| B3 manual power cycle | Distinct boot ID, counter increments exactly +1 again, unchanged fixture/key, fresh Wi-Fi-only SSH and service health, no Mac-side restoration; separately recheck charging and USB recovery. Count at least three distinct boot IDs total, including this authorized manual power cycle. |

Boot actions themselves are outside this read-only tool. If the image has no supported way to observe the persisted root, boot IDs/counter, fixture, or health, mark the respective stage **UNVERIFIED**. Do not infer it from wall-clock time, a TCP connection, or a responsive diagnostic shell. A signed install bundle is provenance, not post-boot evidence. A verified serial transcript or an operator-signed section of the log preserves provenance of the observations; it does not make missing observations valid. Keep this short-session checkpoint separate from the 72-hour stability trial.

## 3. Stop vs recovery

Before a write: stop and leave hardware unchanged. After a write or a failed boot: preserve locally the exact hash/phase, error and read-only diagnostics, and do not automatically reflash, partition, format, or retry. Recovery to the known diagnostic or stock BOOT requires an explicit recovery decision and use of the exact compatible artifact. A stock Android restoration (including any reset prompted by Android) is a separate potentially destructive recovery action. It does not recover overwritten personal USERDATA, and authorization for the Debian USERDATA install is not authorization to erase other partitions or install stock with an automatic reset.
