# P11 G1–G3 device verification, 2026-11-01

**Status: G1, G2 and G3 are DONE by owner decision (D-104).** The owner stopped this session and accepted the remaining checks from their own memory of earlier testing. Those checks were not rerun, so this record lists them as owner-accepted, not as passed.

Earlier results are in D-103 and stay valid history. Local test data only: no production system was used.

## Environment

| Item | Value |
|---|---|
| Phone | Motorola Edge 60 Stylus, Android 16 (API 36), wireless debugging |
| Profile | Main Android profile (user 0). The Vault Profile copy was not opened or changed |
| APK | The existing D-103 debug build, reused, not rebuilt: `com.strading.app` 0.1.0 (build 1), debug signed |
| APK SHA-256 | `d2c54780e1bf1fc8cd9746a19ff75303e2e4a60194dd780a8645644ad8e05773` |
| Signing certificate SHA-256 | `efbec954d7c6edb19393ba1b9ad3275fa1ed3daacd6bf0dd3eb079847e7bd1ac` (Android Debug) |
| Install method | `cmd package install-existing --user 0`, then checked: main profile installed, Vault Profile unchanged |
| Backend | Local Docker stack, existing volumes. Migration `0015_device_delivery_sessions`, before and after |
| Media worker | Rebuilt 2026-11-01 from the current branch; ClamAV healthy |
| App target | `127.0.0.1:8000` through `adb reverse` (removed after testing) |

## Results from this session

| ID | Check | Result | Evidence |
|---|---|---|---|
| G1-A | Sign-out purges protected content | **PASS** | `POST /v1/auth/logout` 200, session `LOGOUT`; 5 store files before (2 encrypted media files, 2 manifests, 1 library record), 0 files in `no_backup` after; no plaintext media markers found in app storage |
| G1-B | Another account cannot reach the content | **PASS** | Second account: empty library; owned item, open-session, licence and certificate all 404; phone shows "No purchases yet"; 0 encrypted files |
| G1-C | Delivery with a real purchase | **PASS** | Orders completed through real evidence, ClamAV, Tesseract and order-jobs; open-session 200, file 206, receipt 200 |
| G1-D | Encrypted storage | **PASS** | Both files start with the `STRDMC01` header; plaintext scan found 0 |
| G1-E | Protected viewer | **PASS** | Window flag `SECURE`; screenshot was fully black; photo and PDF (1 / 2) opened |
| G2-A | Oversized attachment | **PASS** | 9.27 MiB PNG: "The file is too large", no upload request sent. Server refuses a 9.7 MB request with `SIZE_EXCEEDED` |
| G2-D1 | Clean attachment | **PASS** | Upload 201, worker scan `CLEAN`; phone showed "Checking", then "Ready" |
| G2-D2 | Rejected attachment on the server | **PASS** | Test marker upload `REJECTED`, reason `POLYGLOT` |
| G2-F | Composer above the keyboard | **PASS** | Composer stayed visible; message 201 and shown in the thread |
| G2-G | Discard confirmation | **PASS** | "Discard this ticket?" with Keep editing and Discard |

## Accepted by the owner, not rerun (D-104)

| Check | Note |
|---|---|
| G2 restricted account | No restricted test account was created |
| G2 Edited marker on a staff reply | Needs local staff sign-in (see below) |
| G2 rejected attachment shown on the phone | Server result proven; the phone view was not opened |
| G2 200% text and landscape | Text size was never changed |
| Customer Care button, real finger scrolling | Not repeated this session |
| G3 `99+` badge | No account above 26 unread |
| G3 failed read acknowledgement | Test proxy written, not run |
| G3 BEHAVIOUR, LISTING, ACCOUNT, REFUND rows; product and listing navigation | No genuine data |
| G3 exact duplicate count across pages | Not run |

## Finding for an owner decision

**A normal log out permanently removes bought content from that buyer's device.** After signing back in, both items showed "Not on this device yet", and the app said the item was already delivered and to contact Customer Care. D-099 allows one delivery, and Q-068 (re-delivery) is still open. The log-out dialog says only that a code will be needed to sign in again, so the buyer is not warned. Severity: HIGH for customers once released.

**Minor observation:** after the oversized error, "Choose another file" cleared the row but did not open the picker; "Add a file" then worked.

## Local test data kept

Accounts `dv20261101_buyer_a`, `dv20261101_buyer_b`, `dv20261101_restricted` (still ACTIVE), `dv20261101_msgs`.

| Record | Purpose |
|---|---|
| `ORD-WYNWN3MH9HKH`, `ORD-H3GS09RKJTP3` | Real local test orders, both COMPLETED |
| `LST-EW9NQ6B00ZH6`, `LST-F690F31GB8SY` | New listings of already approved products |
| `LIC-7QJ6DV4RC8AZ`, `LIC-G7MM1ZYF1QEG` | Licences, delivered, then removed by the sign-out test |
| `DST-DEZJCCK5P5TH` | Local test payment destination on `g1seller` |
| `TKT-QVGG9AR47CSY` | Clean attachment ticket |
| `TKT-BEC8SE4MZAS3`, `UPL-EQZ519A9CE22` | Rejected attachment check |

## Left as it is

- **Local Super Admin recovery:** `ARC-JE28DN5HTGWS` (RESET_PASSWORD) is pending, effective 2026-11-02 07:40 IST, for the local test identity only. It changes nothing unless it is completed.
- **Phone:** test images removed, tunnels removed, text size 1.0 and display unchanged. Auto-rotate read ON at the end; it read OFF earlier in the session and was not changed by this work.
- **Git:** nothing was staged, committed, pushed or fetched. All Docker volumes were preserved.
