# Android 17 and later: unified ColorOS builds

Starting with Android 17, OnePlus has merged OxygenOS into ColorOS. The
same device and region can therefore use a legacy OxygenOS template for an
Android 16 OTA and a ColorOS template for an Android 17 OTA.

The builder reads the OTA's `META-INF/com/android/metadata` before staging
and selects the firmware family from these fields:

- `android_version < 17`: keep the existing region-based selection
  (`CN` uses COS; other regions use OOS). `X9U` continues to use its existing
  ColorOS templates for every region.
- `android_version >= 17` and `version_name` ending in `(CN01)`: use the
  existing `cos` template. This is the ColorOS China build with the
  Chinese-bloat choice and the OOS preload replacement.
- `android_version >= 17` and `version_name` ending in `(EX01)`: use the
  `cos_global` template. This is the non-China ColorOS build. No Chinese-bloat
  question is shown. SuperHybrid packages pack regional bloat (for example
  `IN_BLOAT`) into `super.img`; RegionalHybrid packages keep it alongside the
  individual logical images.

The template key is not part of the workflow combinations. The user still
selects the normal device, flasher type and region; the OTA metadata chooses
the template. For example, `SuperHybrid Flasher|12|IN` uses the OOS template
for an Android 16 EX01 OTA and `flasher_scripts/12/cos_global/super` for an
Android 17 EX01 OTA. `RegionalHybrid Flasher|12|IN` uses the matching
`flasher_scripts/12/oos/regional` or
`flasher_scripts/12/cos_global/regional` directory.

## OP12 template layout

- `flasher_scripts/12/cos/super`: ColorOS China `SuperHybrid Flasher` template.
  It retains the Chinese-bloat chooser, OOS preload replacement, and the
  dynamic `pack_super_regional` re-packer for Recovery.
- `flasher_scripts/12/cos_global/super`: Android 17 non-China ColorOS
  `SuperHybrid Flasher` template. It contains Windows and Linux fastboot
  scripts and a Recovery updater that flashes the supplied sparse `super.img`
  directly. It has no Chinese-bloat question and no super pack/unpack helper.
  `SuperHybrid Flasher|12|IN` was built successfully against the genuine
  `CPH2573_17.0.0.100(EX01)` full OTA; the same template path is used for
  the other non-CN OP12 regions when their Android 17 OTAs are available.

`flasher_scripts/12/oos/regional`, `12/cos/regional` and
`12/cos_global/regional` are the `RegionalHybrid Flasher` templates. Each has
Windows and Linux fastboot scripts plus a Recovery updater. They do not build
or require a supplied `super.img`: fastbootd deletes and recreates the OP12
logical partitions (or flashes `super.img` when one is placed in the package),
and Recovery extracts the individual logical images to `/sdcard/out`, runs
`pack_super_regional`, then writes the new super image. The CN template keeps
the full-Chinese-bloat choice and replaces `my_preload.img` from
`OOS_FILES_HERE` on No. The OOS and COS Global RegionalHybrid templates have no
Chinese-bloat question.

The SuperHybrid templates require a supplied `super.img`. Otaripper's displayed
`OxygenOS/ColorOS Version` is a tool label, not the builder's family
decision; the metadata fields above select the template.

## Bootloader access choice

OP12 `SuperHybrid Flasher` and `RegionalHybrid Flasher` packages include the extracted
`ABL_FILES_HERE/abl_16.0.3.500.img` (278528 bytes, SHA-256
`97f3861d847896d07593977f0540aff1a574ad8d951d774d4361b7bcbe62429a`).
After the remaining firmware images are flashed, the Windows, Linux and
Recovery scripts ask whether to keep bootloader access:

- Yes: flash ABL 16.0.3.500 to `abl_a` and `abl_b`. This is the older ABL
  used by the OP12 cross-flash test to retain access to the bootloader on
  Android 17 firmware.
- No: flash the package's own `abl.img` to both slots.

The generic image loop excludes both `abl.img` and `abl_16.0.3.500.img`
so ABL is never written twice. The asset lives at
`bloat/12/ABL/abl_16.0.3.500.img` and is staged outside the normal
region bloat directories. In Recovery, Volume-Up selects Yes and
Volume-Down selects No using `volprompt`.

## Observed values

| OTA | android_version | version_name suffix | oplus_hex_nv_id | selected template |
|---|---:|---|---|---|
| PJD110 Android 17 CN | 17 | `(CN01)` | `0x97` | `cos` |
| CPH2573 Android 17 IN | 17 | `(EX01)` | `0x1B` | `cos_global` |

The NV values above are stored as hexadecimal text in the OTA metadata.
`0x97` is decimal 151 and `0x1B` is decimal 27. The existing per-region
`my_company.img` and `my_preload.img` assets are reused for Android 17;
they have not changed across the tested OP12 releases.

## OP12 super partition size

The `SUPER_SIZE_TABLE["12"]` value remains `17179869184` for both the CN
and non-CN variants. EDL `super_def` and `rawprogram` checks for CN
(`10010111`), IN (`00011011`), US (`10100001`), EU (`01000100`), GLO
(`10100111`), and the ROW base all report a 4096-byte block size and a
17179869184-byte super partition. The dynamic-partition group maximum is
17175674880 bytes in every case; that is the group limit, not the super
partition size.

The OP12 `cos_global` template and metadata selection are independent of
the separate, upstream X9U ColorOS implementation. X9U keeps its existing
region-keyed behavior (`CN`, `EU`, `ID`, `IN`, `JP`, `MX`, `MY`, `SG`, `TH`,
`TW`, `VN`, `APC`) and is excluded from the new `cos_global` selection.
