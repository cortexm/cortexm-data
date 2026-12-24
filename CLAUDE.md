# cortexm-data

Register, peripheral and MCU data for ARM Cortex-M microcontrollers, in our
own format. This repository is the **only source of truth**: vendor SVD files
are just an input for import and a reference for comparison.

Status (2026-12-24): the design is decided, only import tools exist, no data
yet. First task is the SPI pilot, see [Next step](#next-step).

## Why

Vendor SVD files repeat the same peripheral in hundreds of files, with
different names and errors. In 213 STM32 SVD files there are 19 407 peripheral
instances but only about 1 600 different layouts, and most of those differ
only by naming or by errors of ST. Each peripheral should be described once,
correctly, and MCUs should only refer to it.

## Data flow

```
vendor SVD, CMSIS headers --(import, compare)--> cortexm-data
                                                   |-> pyswd (reads the data directly)
                                                   |-> io (C++ .hpp, one per block)
                                                   `-> SVD (export for other tools, on demand)
```

- Import only proposes data. After that the data is edited by hand (or by
  Claude) and reviewed as `git diff`. It is **not** regenerated from SVD, and
  there is no layer of SVD patches.
- SVD is an export for tools which read only SVD (Cortex-Debug, Ozone) and for
  comparison with the vendor original. Generated SVD files are neither
  committed nor packaged.
- Exported SVD is complete: vendor peripherals + core peripherals.

## Planned layout

```
data/arm/blocks/      core peripherals: NVIC, SCB, SysTick, MPU, FPU, ...
data/stm32/blocks/    spi_v3, usart_v3, ...
data/stm32/chips/     STM32H743, ... and shared bases (_h7_common)
cortexm_data/         Python package: reader, validation, SVD export
tools/                import and comparison, only in repository
docs/import/          inputs for import, taken over into blocks one by one
```

Already here (moved from previous projects):

- `cortexm_data/svd.py`: SVD reader and writer (ElementTree, order of elements
  by schema)
- `tools/cmsis.py`: CMSIS-Core header to SVD converter, for import of cores
- `tools/variants.py`: unique layouts of one peripheral in all SVD files and
  their differences: `python3 -m tools.variants 'SPI\d' ../svd-stm32/svd`
- `docs/import/read_action.toml`: registers of ST which reading changes
  (`readAction`), needed by pyswd to not break running firmware
- `docs/import/cmsis_masks.toml`: fields with wrong masks in CMSIS headers

- One repository and one PyPI package `cortexm-data` (import `cortexm_data`,
  command `cortexm-data svd STM32H743`).
- ARM and vendor data are never mixed: core peripherals only in `data/arm`,
  vendor peripherals only in `data/<vendor>`. DBGMCU belongs to ST, although
  it lies in the 0xE00xxxxx region.
- Another vendor is another directory in `data/`.

## Format (draft, to be verified by the pilot)

TOML. The examples show the idea, their values are not verified.

Block: one peripheral, shared by all MCUs. Differences between variants are
optional parts (`features`):

```toml
# data/stm32/blocks/spi_v3.toml
features = ["i2s", "autocr", "drds"]

[CFG1.DSIZE]
bits = { lsb = 0, width = 5 }

[AUTOCR]
address_offset = 0x1C
feature = "autocr"
```

Chip: only what is specific for the MCU, `include` for similar MCUs:

```toml
# data/stm32/chips/STM32H743.toml
include = ["_h7_common"]
core = { block = "cm7", features = ["fpu", "mpu"] }

[SPI1]
block = "spi_v3"
base = 0x40013000
features = ["i2s"]
irq = { SPI1 = 35 }
```

```toml
# data/stm32/chips/STM32H753.toml: H743 + crypto
include = ["STM32H743"]

[CRYP]
block = "cryp_v1"
base = 0x48021000
```

- Later entry overrides an included one, `SPI6 = false` removes an inherited
  peripheral.
- Include either a common base of the series or another chip, at most 2-3
  levels. There must be a command which prints the expanded chip table.
- Dual core MCU has a separate chip table for each core (H745 CM7 and CM4), as
  ST has separate SVD files. Private peripherals of both cores have the same
  addresses, so they can't be in one table.

Open questions: representation of enumerated values (shared or inline),
register and field arrays, reset values which differ between MCUs, granularity
of chip tables (SVD name or device), format of data in the wheel, versioning.

## Rules for data

- Nothing is merged "approximately" without a decision. A difference between
  variants is a naming difference, a vendor error, an optional feature, or a
  different block. Decide which one, don't hide it.
- Every decision needs evidence: `ref` to the reference manual section (e.g.
  `RM0433 50.11.3`). When it is only a guess from SVD files, mark it
  `unverified`. Never invent a manual reference.
- New feature: the variant is the same peripheral with something added or
  missing. New block: registers are organized differently (another
  generation).
- Names: use the name from the reference manual, or the one ST uses in most
  SVD files. Don't invent names and don't take renames made for Rust by
  stm32-rs or stm32-data.
- Core, FPU, MPU and TrustZone come from the pack description (`.pdsc`:
  `Dcore`, `Dfpu`, `Dmpu`, `Dtz`), not from `<cpu>` in SVD, which is wrong in
  some files (C0 and G0 say CM0 instead of CM0+).

## Checks (every build)

- Format: overlapping fields and addresses, field outside of register, unknown
  block or feature, include cycle.
- Comparison: SVD exported from our data against the vendor original, with a
  report of all differences per chip. Each difference must be intended.

## Update from vendor

1. Update the archive (`svd-stm32`) with new vendor files.
2. Script compares the **old original with the new original**. What the vendor
   didn't change is not reviewed again, even when our data differ from it.
3. Script assigns peripherals which match a known block exactly, creates the
   chip table and proposes `include` by the most similar chip.
4. Script lists the rest with the nearest block and differences. Claude or a
   human decides, following the rules above.
5. Checks, then review of `git diff` by the user.

Scripts do everything deterministic, Claude only the ambiguous rest.

## Related repositories

Checked out next to this one (`../`):

| repository | role |
|---|---|
| `svd-stm32` | archive of original ST SVD files (213 files in `svd/<SERIES>/`), `tools/update.py` downloads them from the ST pack server |
| `svd-cortexm` | archive of ARM CMSIS_6 headers `core_cm*.h` (`cmsis/`). ARM has no usable SVD of cores |
| `pyswd` | SWD debugger in Python, consumer. Branch `v2-port` reads SVD packages through entry point group `cortexm.svd`, to be switched to this package |
| `io` | C++ register library, consumer. `gen/stm32_regs.py` generates headers `<kind>_<version>.hpp` from embassy stm32-data, to be switched to this data |

Archives (`svd-*`) hold only unchanged originals, their source, version and
license, the download script, and `devices.json` (facts extracted from the
pack description: device -> core, SVD, access port; `Dfpu`, `Dmpu` and `Dtz`
are to be added). No patches, no builds, not on PyPI.

They still contain patches and package builds from the previous design. These
builds need the deleted tool `svd-patch`, so they (and CI of the archives) no
longer work and are to be removed. Exception: `pyswd` branch `v2-port` reads
locally built `svd-stm32/svd_stm32/<SERIES>/*.svd` (ignored by git, with
`read_action` patches) until it is switched to this package, don't delete
them before. Originals are in `svd-stm32/svd/`.

Missing in `svd-stm32`: STM32L4+ (pack `stm32l4plusxx_dfp`), chips from newer
packs (H543/H553, U335/U345).

Other sources worth importing once: [stm32-rs](https://github.com/stm32-rs/stm32-rs)
(enumerated values, fixes) and
[stm32-data](https://github.com/embassy-rs/stm32-data) (same idea as this
project, useful for comparison of block versions).

Licenses: data is derived from ST and ARM files, keep their notices.

- ST SVD files: Apache-2.0 in the header of each file (211 of 213), STM32H7P
  files without a header are under BSD-3-Clause of their pack.
- CMSIS headers: Apache-2.0.
- Rest of most ST packs (`.pdsc`, headers, flash algorithms) is under SLA0044,
  which forbids open source terms: never commit these files, not even into the
  archives.

## Next step

SPI pilot, whole path for one peripheral: blocks -> chip tables (only SPI) ->
exported SVD -> comparison with originals -> `.hpp` for io. It verifies the
format before other peripherals are imported. After SPI: USART. The hardest
will be TIM, ADC and RCC (RCC is different on almost every MCU).

Analysis of SPI already done (904 instances, `SPI<n>` including secure
aliases; register names, field names and bits compared; reset values and enums
not compared):

- 26 variants in SVD files, 14 after unifying names, 10 after fixing probable
  errors of ST. Expected result: about 3 blocks with features.

| generation | variant | series |
|---|---|---|
| 1. no FIFO (`DFF`) | full | F2, F4, L0, L1 |
| | no `FRF` | F1 |
| | no `FRF`, no I2S | F100, F102 |
| 2. FIFO (`DS`, `FRXTH`) | I2S, `ASTRTEN` | F7, C0, part of G0, WB0, WL |
| | I2S, no `ASTRTEN` | F0, F3, part of G0, G4 |
| | no I2S | L4, L5, U0, WB1/3/5 |
| 3. new (`CFG1`, `TXDR`) | I2S, `TSER`, `UDRDET` | H7 (without H7R/S) |
| | I2S | H5, N6, H7R/S, part of C5 |
| | I2S, `DRDS` | G5, H7P, part of C5 and H5 |
| | `AUTOCR`, no I2S | U3, U5, WBA |

- Same thing under different names: `RxCRC`/`RXCRC` (whole U3 has mixed case),
  `FTHLV`/`FTHVL`, `DXPIE`/`DPXPIE`, `RDIOM`/`RDIMM`, `RCRCINI`/`RCRCI`,
  `TCRCINI`/`TCRCI`, `FRE`/`TIFRFE`/`_FRE`, `ASTRTEN`/`ASTREN`, `I2SE`/`SE2`,
  `I2SCFGR`/`CGFR` (H7), `CRCL`/`DFF` (generation 2), register prefix `SSP`
  and `SPI2S_` (WL3).
- Probable errors of ST, to be verified in manuals: missing `CFG1.DSIZE` (part
  of U5), 1 bit wide `TXCRC` (WL3), missing `SR.CHSIDE` and `SR.UDR` (G4),
  extra ID registers at 0x3F0 (part of G0).
- To be verified: `DRDS` and `ASTRTEN` are present only on some MCUs of the
  same series (C531 has `DRDS`, C5J1 doesn't).

## Conventions

- Python 3.13+ (Python of Debian stable), CI tests on 3.13 and 3.15.
- Tests: `python3 -m unittest discover`.
- CI: `tests.yml` on push, `publish.yml` on GitHub release (trusted
  publishing, environment `pypi`), version from git tag (setuptools-scm).
- Code, comments and documentation in English.
