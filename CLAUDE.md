# io-data

Register, peripheral and MCU data for ARM Cortex-M microcontrollers, in our
own format. This repository is the **only source of truth**: vendor SVD files
are just an input for import and a reference for comparison.

Status (2026-12-26): pilot of the format is in progress on STM32F407 and
STM32L476 (real MCUs are available for measuring). All peripherals of STM32H743
(RAMECC is only by the manual), STM32L476, STM32F407, STM32F303xB/xC, STM32L152xE and
STM32F072 are done and measured. STM32F030 and STM32F031 are done only by manuals, SVD and
headers, they will be measured when a board is available. All cores of MCUs in the archive
`svd-stm32` are done: M0, M3, M4 and M7 are measured, M0+, M33 and M55 are only by manuals
and headers of ARM. All these chips have also memories, DMA requests, names of triggers and
limits of clocks, by manuals and datasheets (not measured). Other 82 MCUs of F0, F3, F4, L1
and L4 are imported automatically by `tools/importer.py`, not reviewed, all of them have all
peripherals, DMA requests, memories and vendor values, and of clocks only the limit of the
core. All 92 chips have pins and their alternate functions, by `STM32_open_pin_data`, a half
of the tables is compared with datasheets.
Headers for io are missing, see [Next step](#next-step).

## Why

Vendor SVD files repeat the same peripheral in hundreds of files, with
different names and errors. In 213 STM32 SVD files there are 19 407 peripheral
instances but only about 1 600 different layouts, and most of those differ
only by naming or by errors of ST. Each peripheral should be described once,
correctly, and MCUs should only refer to it.

## Data flow

```
vendor SVD, CMSIS headers --(import, compare)--> io-data
                                                 |-> pyswd (reads the data directly)
                                                 |-> io (C++ .hpp, one per variant of block,
                                                 |   and linker scripts)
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
io_data/                         Python package: reader, validation, SVD export
io_data/data/                    data, inside of the package to get into wheel
    arm/blocks/nvic/v7m.toml     core peripherals: NVIC, SCB, SysTick, MPU, ...
    arm/cores/cm7.toml           cm0plus, cm7, ...: blocks of core, addresses
    stm32/blocks/spi/v3.toml     spi_v3, usart_v3, ...
    stm32/h7/43.toml             STM32H743, ... and shared bases (_h7_common)
    stm32/pins/f417.toml         functions of pins, one table for each silicon
    stm32/sources.toml           pack and version of each imported series
tools/                           import and comparison, only in repository
docs/import/                     inputs for import, taken over into blocks one
                                 by one
```

`data/` in the rest of this document means `io_data/data/`.

Path of a file is its name, nothing is there twice:

- Chip is its path without slashes, directories in upper case: `stm32/f0/31.toml` is
  `STM32F031`, `stm32/f3/03xC.toml` is `STM32F303xC`. Each directory of a vendor except
  `blocks`, `cores` and `pins` is a series.
- Block is its path with `_` instead of slashes: `blocks/adc/l1.toml` is `adc_l1`,
  `blocks/rtc/v2_l1_cat1.toml` is `rtc_v2_l1_cat1`. The directory is the kind of the
  peripheral. There are no directories of series, most blocks are shared by more of them.
- Shared base of chips has the name of its file, starting with `_`.
- Data always use only names (`block = "adc_l1"`, `include = ["STM32H743"]`), never
  paths. The same name of two files is an error.

Already here:

- `io_data/reader.py`: reads blocks and chips, all checks of the format
- `io_data/memory.py`, `io_data/dma.py`, `io_data/clock.py`, `io_data/pin.py`: parts of
  the reader for memories and values programmed by the vendor, for DMA requests, for
  limits of clocks, and for pins. `io_data/common.py`: helpers shared by all of them.
  Consumers use only the reader: `Chip.memories(code)`, `Chip.flash_codes`,
  `Chip.factory`, `Chip.dma_routes('USART1_TX')`, `Chip.dma_requests('DMA1', 4)`,
  `Chip.clocks.limit('HCLK', 'SCALE1')`,
  `Chip.clocks.flash_settings(168000000, 'SCALE1', 3300)`,
  `Chip.pins['PA9']` is `{'TIM1_CH2': 1, 'OTG_FS_VBUS': None, ...}`,
  `Chip.function_pins('USART1_TX')` is `{'PA9': 7, 'PB6': 7}`
- `io_data/export.py`: chip to SVD, with `<cpu>` and core peripherals when
  the core of the chip is described. `export(chip, core=False)` is only the vendor
  part, for comparison with SVD files of ST, which don't have any core
  peripherals
- `io_data/device.py`: names of devices, `Data.find_chips('STM32F303VCT6')` is
  `{'STM32F303xC': ('C',)}`, the code of FLASH size is for `Chip.memories(code)`.
  `Chip.dev_id` is DEV_ID, more chips have the same one
- `io_data/cli.py`: `io-data list`, `chip STM32F407` (expanded
  table), `svd STM32F407`. A device can be there, too: `chip STM32F303VCT6`
- `tools/compare.py`: comparison with vendor originals:
  `python3 -m tools.compare ../svd-stm32/svd [CHIP ...]`
- `tools/measure.py`: reset values measured on a real MCU by pyswd (installed
  in `../.venv`), MCU is reset. Clocks are enabled by linked bits of RCC, or by
  `--set` when the chip has no RCC yet:
  `../.venv/bin/python -m tools.measure STM32H743 'SPI.*' --under-reset`
  `../.venv/bin/python -m tools.measure STM32L476 'GPIO.*' --set 0x4002104C=0xFF`.
  Name of a core instead of the chip measures only the core, so any MCU with it
  can be connected: `... -m tools.measure cm3 '.*'`
- `io_data/svd.py`: SVD reader and writer (ElementTree, order of elements
  by schema)
- `tools/cmsis.py`: CMSIS-Core header to SVD converter, for import of cores
- `tools/variants.py`: unique layouts of one peripheral in all SVD files and
  their differences: `python3 -m tools.variants 'SPI\d' ../svd-stm32/svd`
- `tools/manual.py`: registers, fields and constants listed from the text of a
  reference manual, with `--chip` compared with our data:
  `python3 -m tools.manual ../_doc/stm32/RM0433_H743.txt SYSCFG --chip STM32H743`,
  or only one section, when names in the manual are shared:
  `... 'TIM(?:x|1)' --section 38.4 --chip STM32H743 --peripheral TIM1`.
  It reports also fields with `rc_w1`, `rc_w0`, `rs` or `t` in the manual, or
  with "writing 0/1" in our description, which don't have `write_action`
- `tools/draft.py`: draft of a block (TOML) from SVD and text of a manual,
  differences of both sources are in its comments, constants are missing:
  `python3 -m tools.draft ../svd-stm32/svd STM32H743 CEC --manual
  ../_doc/stm32/RM0433_H743.txt`. With `--check` instead of the peripheral it
  compares drafts with our reviewed data, so it says how reliable they are
- `tools/importer.py`: chip tables of MCUs which nobody has described, made of our
  blocks: `python3 -m tools.importer F4` (a series), `STM32F405` (some of them),
  with `--dry-run` only prints it. `--check` hides each described chip, imports it
  and compares the result with our data, to be run after each change of its rules.
  See [Automatic import](#automatic-import-of-other-mcus)
- `tools/pins.py`: writes tables of pins of all described chips from
  `STM32_open_pin_data`: `python3 -m tools.pins`. `--chip STM32F407` prints `[pins]`
  for a chip described by hand. Comparison with tables of alternate functions in a
  datasheet (`pdftotext` of poppler is needed):
  `python3 -m tools.pins --datasheet ../_doc/stm32/DS8626_F407.pdf STM32F407`
- `tools/header.py`: comparison with CMSIS device headers of ST: addresses, bits,
  constants, access and interrupts, headers don't have reset values:
  `python3 -m tools.header ../_sources/cmsis-device-h7/Include/stm32h743xx.h
  STM32H743`,
  or only a part of it: `... --peripheral 'SPI.*' --kind bits --kind missing`.
  Only differences without a note are printed, `--all` prints all of them.
  Header of ARM is compared with the core of the chip, or only with a core:
  `python3 -m tools.header ../svd-cortexm/cmsis/core_cm7.h STM32H743`,
  `python3 -m tools.header ../svd-cortexm/cmsis/core_cm33.h cm33`
- `tools/matrix.py`: generates `docs/STM32-matrix.md`, the TODO list of all STM32
  MCUs with what is described and measured, to be run after each change of a chip
  table: `python3 -m tools.matrix ../svd-stm32/svd`. Each kind of peripheral has its
  column (`_KINDS`), a table has only columns which its series needs. Priority is the number of
  GitHub repositories in `docs/usage.toml`, updated only with `--update-usage`.
  Sizes of RAM in `docs/ram.toml` are from `.pdsc` files, updated only with
  `--update-ram ../_sources/stm32-data-generated/data/chips`. These files don't
  have all memories (only the AXI SRAM of H7), so sizes which differ from
  stm32-data are marked as doubtful. The ones verified in a manual or datasheet
  are in `_RAM_BY_MANUAL` of the tool, with the number of the document.
  Peripherals of 15 MCUs without SVD in the archive (L4+, H543, U335, ...) are
  from CMSIS headers of ST in `docs/peripherals.toml`, updated only with
  `--update-peripherals`
- `docs/import/read_action.toml`: registers of ST which reading changes
  (`readAction`), needed by pyswd to not break running firmware
- `docs/import/cmsis_masks.toml`: fields with wrong masks in CMSIS headers
- `docs/import/dma_requests.toml`: DMA requests of imported MCUs by manuals, only what
  differs from a chip described by hand
- `docs/import/memories.toml`: the same for memories and vendor values

- One repository and one PyPI package `mcu-io-data` (import `io_data`,
  command `io-data svd STM32H743`). PyPI refuses `io-data`, it is too similar to
  `iodata`. Only the name on PyPI differs.
- ARM and vendor data are never mixed: core peripherals only in `data/arm`,
  vendor peripherals only in `data/<vendor>`. DBGMCU belongs to ST, although
  it lies in the 0xE00xxxxx region.
- Another vendor is another directory in `data/`.
- Scope: start with the minimum (registers, chips, cores, interrupts, memories, DMA
  requests, triggers, limits of clocks, pins and their alternate functions), extend
  only when a consumer needs it. Packages and positions of pins in them are out for now.
  Sections of a linker script, computing of PLL and anything else specific for C++
  don't belong here at all, they are in io.

## Format (draft, to be verified by the pilot)

TOML. The examples show the idea, their values are not verified. Not
implemented in the reader yet: `secure_offset`. Unknown attribute is an error.

Block: one peripheral, shared by all MCUs. Differences between variants are
optional parts (`features`):

```toml
# data/stm32/blocks/spi/v3.toml
features = ["i2s", "autocr", "drds"]

[CFG1.DSIZE]
bits = { lsb = 0, width = 5 }

[AUTOCR]
address_offset = 0x1C
feature = "autocr"
```

Chip: only what is specific for the MCU, `include` for similar MCUs:

```toml
# data/stm32/h7/43.toml
include = ["_h7_common"]

[core]
block = "cm7"
features = ["fpu", "mpu"]
priority_bits = 4
interrupts = 150

[core.FPU]
irq = { FPU = 81 }

[SPI1]
block = "spi_v3"
base = 0x40013000
features = ["i2s"]
irq = { SPI1 = 35 }
```

```toml
# data/stm32/h7/53.toml: H743 + crypto
include = ["STM32H743"]

[CRYP]
block = "cryp_v1"
base = 0x48021000
```

- Upper case keys are names from the manual (peripherals, registers, fields,
  constants), lower case keys are attributes of our format. Names are always
  converted to upper case (`RxCRC` -> `RXCRC`), so they can't collide with
  attributes.
- Registers at the same address (`CCMR1` input and output of TIM) must be
  marked: `alternative = "HSICFGR"` is the name of the other one. Overlap which
  is not marked is an error. It is checked for each variant, registers of
  different variants can overlap.
- The same register at more addresses is described once, with
  `aliases = { C1_AHB3ENR = 0x134 }`.
- `reset_mask`: bits with a defined reset value, without the ones programmed in
  factory (calibration) or depending on the reset source. Default is all.
- `write_action`: field is changed by writing 1 or 0, the other value does
  nothing. Consumers write the neutral value to such fields when they change
  another field of the register (read-modify-write). Names are from
  `modifiedWriteValues` of CMSIS-SVD, only these four are allowed until another
  one is needed:

  | manual | `write_action` | neutral value |
  |---|---|---|
  | `rc_w1` | `oneToClear` | 0 |
  | `rc_w0` | `zeroToClear` | 1 |
  | `rs` | `oneToSet` | 0 |
  | `t` | `oneToToggle` | 0 |

  At a register it is the default for its writable fields, a field can have its
  own. `Field.write_action` in the reader is always final. When only some fields
  have it, it is only at them, there is no value for "none". It doesn't change
  `access`: flag cleared by writing 1 stays `read-write`.
- Evidence for `write_action` is the type of access below the bits in the
  manual, or its text: FDCAN and SDMMC have only `rw` there. When the text says
  that `rs` is wrong, or it is in doubt, the field doesn't have it, only a note
  `{ ref = "RM0433 8.7.26", write_action = "oneToSet" }` in `original`. Wrong
  `oneToSet` would clear the bit by a change of another one.
- Feature only adds something. When the same field has other bits, it is another
  block, which includes the first one and has only the differences:
  `spi_v3_16b` is `include = ["spi_v3"]` with `[CFG1.DSIZE]` and
  `bits = { width = 4 }`. Tables are merged in the same way as in chips, only
  `variants` are not taken over. Each block has its own headers in io, so SPI1
  and SPI4 of H743 have different types.
- The same with another meaning of a constant: speeds of GPIO are `LOW`, `MEDIUM`,
  `HIGH` (2) and `VERY_HIGH` (3) in F4, L1, L4 and H7, but `LOW`, `MEDIUM` and `HIGH`
  (3) in F0 and F3, so they have `gpio_v2_f0`.
- Array of fields: `bits = { lsb = 0, width = 2, count = 16 }` is `MODE0` to
  `MODE15`, optional `step` (default: width) and `first` (first number).
  `skip = [45]` are numbers which don't exist, their bits are reserved.
  Irregular array has a list instead: `bits = { lsb = [0, 6, 16, 22] }`.
- Array of registers: the same `count`, `step` (default: size), `first` and
  `skip` directly at the register, next to `address_offset`:
  `[SxCR]` with `count = 8` and `step = 0x18` is `S0CR` to `S7CR`. It has one
  reset value for all, or a list with the one of each register. It can't have
  `aliases`, and its `alternative` is an array at the same addresses.
- Array can have letters instead of numbers, `first` is then a letter:
  `[xCR1]` with `count = 2` and `first = "A"` is `ACR1` and `BCR1`. It can't
  have `skip`.
- Lower case `x` in a name of an array (registers and fields) is the place of
  the number, without it the number is at the end: `[CR.CCxE]` is `CC1E`,
  `CC2E`, ... Constants are shared by the whole array, without the number.
- Field in two parts is two fields: the lower part has the name, the higher one
  also numbers of its bits, `OC1M` and `OC1M_3`, `TS` and `TS_4_3`. Constants
  are only at the lower part.
- Constants are inline at the field: `[MODER.MODE.values]`,
  `INPUT = { value = 0, description = "..." }` or only `INPUT = 0`.
- Reset value: default in block, a chip can override it for one instance (it
  differs even between SPI of the same MCU). Name of an array there changes all
  its registers, name of one of them (`ID_MMFR0`) only that one.
- Secure alias (TrustZone) is the same instance, not another peripheral. Its
  offset is always 0x10000000 in ST SVD files (4 190 instances), so the chip
  has only `secure_offset`, a peripheral without the alias `secure = false`.
- Core table `data/arm/cores/cm7.toml` lists core blocks and their addresses,
  `core.block` in chip refers to it. Chip adds what the vendor selects:
  optional parts (`features`), number of NVIC priority bits (`priority_bits`)
  and of interrupts (`interrupts`).
- Peripheral in the core table with `feature` exists only when the chip has it
  (`MPU` with `mpu`). Features without a peripheral (`icache`, `fpu_dp`) are only
  information for consumers and for `<cpu>` in SVD.
- Tables in `core` of a chip are merged over the core table: `[core.SCB]` with
  `reset_value = { CPUID = 0x411FC271 }`, `[core.FPU]` with `irq`,
  `core.ETM = false`. The core table must have the peripheral, the chip can't add
  another one.
- Revision of the core (`r1p1`) is not in data, it is read from the reset value of
  `SCB.CPUID`.
- `Chip.peripherals` are only the ones of the vendor, `Chip.core.peripherals` of
  the core, `Chip.all_peripherals` both. Their names and addresses must differ.
- `feature` can be required by a register, a field or a constant. A list means
  that all of them are needed: `feature = ["ch34", "dma"]`.
- Field which only turns something on or off, and its name says so (`UE`,
  `TXEIE`), has no constants, consumers use true/false. One bit field which
  selects one of two things (`CPOL`, `PS`) has them.
- Included tables are merged by keys: later value overrides the included one,
  lists (`features`) are replaced as a whole. `SPI6 = false` removes an
  inherited peripheral, `CR2 = false` in a block an inherited register, field or
  constant.
- Include either a common base of the series or another chip, at most 2-3
  levels. There must be a command which prints the expanded chip table.
- One SVD file can be for more different MCUs. Each of them has its own table and
  the name of the file is in it: `svd = "STM32F303"` in `STM32F303xC`. Default is the
  name of the chip. Notes for the comparison (`svd = [...]`) use the name of the file.
- `devices = ["STM32F303xB", "STM32F303xC"]` in each chip: all MCUs which it describes, in the
  way as ST writes them. `x` is any code of pins, a letter is there only when chips differ by it
  (`STM32F412CE`), `STM32L151xB-A` is the version A (`STM32L151CBT6A`). It isn't taken over by
  `include`. One device in two chips is an error (a test), codes of FLASH size must be the ones
  of `memory`. It is also the description of the chip, unless it has its own `description`.
- Dual core MCU has a separate chip table for each core (H745 CM7 and CM4), as
  ST has separate SVD files. Private peripherals of both cores have the same
  addresses, so they can't be in one table.

Bits which control another peripheral (clock enable, reset, kernel clock) are
in one RCC block shared by the series, not in chip tables. Each of them is
linked to its peripheral, and the chip has it only when it has the peripheral:

```toml
# rcc_h7
[APB1LENR]
role = "enable"
SPI2EN = { bits = { lsb = 14 }, peripheral = "SPI2" }

[AHB1ENR]
role = "enable"
ADC12EN = { bits = { lsb = 5 }, peripheral = ["ADC1", "ADC2", "ADC12_COMMON"] }
```

- More peripherals: the bit exists when the chip has at least one of them. Bits
  which are not linked always exist.
- Clock of a memory is linked in the same way by `memory = "BKPSRAM"`, and
  `Chip.linked('BKPSRAM')` finds it.
- `role` of a register (`enable`, `reset` or `freeze`) says what its linked bits do.
  `Chip.linked('SPI2')` finds them, so consumers don't need their own tables.
- `freeze` are bits of DBGMCU which stop a peripheral when the core is halted by a debugger:
  `Chip.linked('IWDG', 'freeze')`. For I2C it is only the timeout of SMBus, for CAN only the
  receive registers. FDCAN of H743 doesn't have any. DBGMCU of F0 needs its clock first
  (`Chip.linked('DBGMCU')`).
- `incomplete = true` in a chip: not all its peripherals are described yet, all
  linked bits are kept. `io-data chip` prints what is missing.
- `imported = true` in a chip: made by `tools/importer.py`, nobody has reviewed it, and
  the tool can write it again. Who fixes something there by hand changes it to
  `imported = "changed"`, the tool then never touches it. After a review of the whole
  chip the attribute is removed. Consumers have `Chip.imported` for both.
- Reason: in the same series the same bit controls the same peripheral. In H7
  (22 SVD files) 233 bits, only 12 with more names. Exceptions in other series
  are different peripherals (F3 `APB1ENR` bit 30: `CEC` or `I2C3`), there will be
  two fields at the same bit, each linked to its own peripheral (overlap is not
  allowed by the reader yet).
- Bit of a missing peripheral can still work in silicon: H743 has bits of CRYP,
  DSI and WWDG2, which only other MCUs with the same DEV_ID have. F407 and L476
  don't have bits of missing GPIO. So "bit can be set" doesn't prove that the
  peripheral exists.
- Generated header is shared by the whole series, so it has all bits.

Memories are in the chip table, `[memory]` can have a `ref` for all of them:

```toml
[memory]
ref = "RM0316 3.1, 3.2, 3.3, 4.2.1, 4.2.3, DS9118 table 2"

[memory.FLASH]
description = "Main memory"
base = 0x08000000
size = { B = "128K", C = "256K" }
access = "rx"
dma = ["DMA1", "DMA2"]
sectors = [{ count = 128, size = "2K" }]
program = [2]

[memory.CCM]
base = 0x10000000
size = "8K"
access = "rwx"
dma = []
```

- `size` is a number of bytes, `"64K"` or `"1M"`. When it depends on the code of FLASH
  size in the name of the device (STM32F303V**C**), it is a table with all codes. Each
  table of sizes in a chip must have the same codes.
- `access`: letters of `rwx`. FLASH, EEPROM and OTP are without `w`, they are written by
  their peripheral.
- `dma`: required list of all masters (DMA, ETH, USB, LTDC, ...) which can access it.
  `[]` is none, so a missing answer can't be mistaken for it.
- `aliases = [0x...]`: other addresses of the same memory. Bit-band and the remap of
  address 0 aren't there.
- `sectors`: what can be erased at once, from the beginning of each bank. Smaller size
  has only the first ones. `program`: possible numbers of bytes written at once, the
  first one is the smallest. `erased`: value of an erased byte, default is 0xFF (L1 has
  0).
- `banks = { count = 2, step = "1M" }`: size is of all banks together. Default step is
  the size of one bank, a bigger one makes a hole (H743xG).
- `backup = true`: it keeps its content by VBAT. `peripheral`: it belongs to it
  (packets of USB, messages of FDCAN). None of these is counted to the sum of RAM
  (`Memory.is_ram`). CCM, ITCM and DTCM are counted, in the same way as in datasheets
  and in `docs/ram.toml`.
- `spread = 2`: only 2 of each 4 bytes exist (USB packets of F303 and L152), `size` is
  without the holes.
- Overlap of memories, of their aliases, or with a peripheral is an error.

Values programmed by the vendor:

```toml
[factory]
UID = { address = 0x1FFFF7AC, size = 12, ref = "RM0316 34.1" }
TS_CAL1 = { address = 0x1FFFF7B8, size = 2, temperature = 30, vdda = 3300, ref = "DS9118" }
```

- `temperature` (°C) and `vdda` (mV) are conditions of a calibration. `address` can be a
  list, when the value isn't continuous (UID of L152).

Limits of clocks, all frequencies are the highest ones in MHz (the reader has Hz):

```toml
# F407
[clocks]
ref = "RM0090 3.5.1, 5.1.3, 7.2, DS8626 tables 14 and 15"

[clocks.max]
SYSCLK = { SCALE1 = 168, SCALE2 = 144 }
HCLK = { SCALE1 = 168, SCALE2 = 144 }
PCLK1 = 42
PCLK2 = 84

[clocks.scales]
SCALE1 = { settings = "PWR.CR.VOS=SCALE1" }
SCALE2 = { settings = "PWR.CR.VOS=SCALE2" }

[[clocks.flash]]
vdd = 2700
"ACR.LATENCY" = [30, 60, 90, 120, 150, 168]

# H743, only one of the scales
[[clocks.flash]]
scale = "SCALE0"
"ACR.LATENCY" = [70, 140, 210, 225, 240]
"ACR.WRHIGHFREQ" = [70, 185, 240]
```

- Clocks are only `SYSCLK`, `HCLK`, `PCLK` (one APB) or `PCLK1` to `PCLK4`. `SYSCLK` is also
  the limit of the core. Clocks of timers can be faster than their bus, they aren't here.
  The bus of a peripheral isn't here either, it is known from RCC (`SPI2EN` is in
  `APB1ENR`).
- A limit is a number, or a table by the voltage of the core with all `scales`. Names of
  scales are constants of `VOS`, only `SCALE0` of H743 isn't one of them.
- `settings` of a scale: list of `PERIPHERAL.REGISTER.FIELD=CONSTANT`, separated by a comma,
  all of them are needed. A number instead of the constant is only for a field without
  constants. `vdd` is the lowest supply voltage in mV.
- `flash`: how fields of FLASH depend on the frequency. The first item of a list is for value
  0, the next one for 1, ... There is one table for each `scale` and `vdd` on which they
  depend. `clock` is the one they depend on, default is `HCLK` (`SYSCLK` in F0).
- Chip table doesn't know the revision: `SCALE0` of H743 (480 MHz) isn't in revisions Y and
  W, it is only in the description of the scale.

Pins and their functions are in a table shared by all chips with the same silicon, the chip
only refers to it:

```toml
# data/stm32/pins/f417.toml
PA9 = { TIM1_CH2 = 1, I2C3_SMBA = 4, USART1_TX = 7, OTG_FS_VBUS = true }

# F302xC
[pins]
table = "f303"
missing = ["COMP3_*", "COMP5_*", "COMP7_*", "DAC1_OUT2", "OPAMP3_*", "OPAMP4_*"]
```

- Name of a function is the name of our peripheral and the signal, as in DMA requests. The
  number is the one for `AFRL` and `AFRH`, `true` is without a number: analog functions, and
  the ones turned on by the peripheral itself (`PWR_WKUP`, `RCC_OSC_IN`).
- Functions of peripherals and pins of ports which the chip doesn't have are left out
  automatically, `I2S2_*` belongs to `SPI2` with the feature `i2s`. `missing` is only what
  can't be known from it: patterns of pins (`PC1[0-3]`), functions, or `PIN.FUNCTION`
  (`PB10.I2C1_SCL`). A pattern which matches nothing is an error.
- Functions of the core and of the system have no peripheral: `SWDIO`, `JTDI`, `TRACED0`,
  `EVENTOUT`, `IR_OUT` (`owner()` in `io_data/pin.py`).
- Number other than 0 is an error when the port has no `AFRL` or `AFRH`.
- One table is for all packages, so a pin can be missing in the package which is used.
- Names are by manuals: `SPDIFRX_IN1` to `IN4` (CubeMX has 0 to 3), `RTC_OUT` for its alarm
  and calibration, too. Two names of one signal at the same pin are there only once:
  `FMC_D0` without `FMC_DA0`, `USART1_RTS` without `USART1_DE`.
- `imported = true` in a table: `tools/pins.py` can write it again. Who fixes something there
  removes it.

DMA requests are at the peripheral which selects them, DMA or DMAMUX:

```toml
# F407: stream = channel
[DMA2.requests]
USART1_TX = { 7 = 4 }
TIM1_CH1 = { 1 = 6, 3 = 6, 6 = 0 }
TIM1_CH3 = { 6 = [0, 6] }

# F303: only one place, or by remap in SYSCFG
[DMA1.requests]
USART1_TX = { 4 = true }
TIM16_UP = { 3 = "TIM16_DMA_RMP=DMA1_CH3", 6 = "TIM16_DMA_RMP=DMA1_CH6" }

# H743: the number is valid for all channels
[DMAMUX1]
outputs = ["DMA1", "DMA2"]
[DMAMUX1.requests]
USART1_TX = 42
```

- Name of a request is the name of our peripheral and the signal: `USART1_TX`,
  `TIM1_CH1`, `TIM1_UP`, or only the peripheral (`ADC1`). Unknown peripheral is an error.
- Text is a list of settings `FIELD=CONSTANT` of SYSCFG, separated by a comma, all of them
  are needed.
- `outputs` of a multiplexer: its channels are divided to these DMA in their order.
- The block says how channels are described: `channels = "SxCR"` is the array of them,
  `request = "SxCR.CHSEL"` the field with the number (`CSELR.CxS` when it is in a shared
  register), without it requests are fixed.
- When all requests of a chip are only numbers, they are also constants of that field
  automatically (`DMAREQ_ID`), they are not written twice.
- `Chip.routes` are both directions: channels for a request, requests of a channel. Each
  `Route` has all fields which must be set (`settings`).

Constants which depend on the chip (sources of triggers and inputs) are in the chip:

```toml
# F303, only the first ones
[ADC1.values]
"CFGR.EXTSEL" = { TIM1_CC1 = 0, TIM1_CC2 = 1, TIM1_CC3 = 2, TIM2_CC2 = 3 }

[ADC2]
values = "ADC1"
```

- They are at the peripheral, `values = "ADC1"` are the same ones as at another one.
- When the meaning is the same in all chips, constants are in the block. Having them at
  both places is an error.
- Names of sources: `TIM1_CC1`, `TIM1_TRGO`, `EXTI11`, `COMP1_OUT`, `LSE`, `RTC_WKUP`,
  `SOFTWARE`, `GPIO` (the pin), `NONE`. When a number has two of them, it is one name
  with a description.
- Other common names: `CYCLES_1_5` (sampling, delays), `MV2100` (voltage levels), `OFF`,
  `LEVEL1`, ... (brownout), `CK_INT_N2`, `DTS_DIV2_N6` (filters: clock and number of
  samples).
- Field which is a plain number (count, divider, address, channel, trim) has no
  constants.
- Two constants with the same value in one field are an error.

Constants: data hold only the name of the value (`BIT8`), generator of io adds
the name of the field: `Cr1::M0_BIT8`. Fields are in the same scope in C++, so
`<FIELD>_<VALUE>` must not be equal to another field of the register. It is
rare, but possible: ST has fields `OC1M` and `OC1M_3`, `OFFSET` and
`OFFSET_EN`. Collision is an error in checks of data, the value is then renamed
by its meaning, there is no automatic suffix.

Variants: block in data is only one, but it names the used combinations of
features and io gets one header for each of them (`gpio_v2_f0.hpp`):

```toml
# gpio_v2
[variants]
f0 = ["brr"]
f4 = []
```

- Chip lists only `features`, the generator finds the variant by them. A
  combination used by a chip and not named in the block is an error.
- When instances in one chip differ (SPI1 with I2S, SPI2 without), the chip
  uses the variant with the union of their features, so it has one type.
- When they differ too much, each kind has its own block, which only includes
  the full one: `tim_v2_basic` is `include = ["tim_v2"]` with its own
  `variants`. Otherwise TIM6 would have the type of TIM1.

What differs from the original is noted at the register or field, so the
reason isn't lost and the comparison knows the difference is intended:

```toml
# spi_v3
[CFG1.FTHLV]
bits = { lsb = 5, width = 4 }
original = [{ svd = ["STM32H743"], name = "FTHVL" }]

# spi_v2
[TXCRC.TXCRC]
bits = { lsb = 0, width = 16 }
original = [{ svd = ["STM32WL3*"], width = 1 }]
```

Besides `svd` (list of patterns) also `ref` can be there, when the manual uses
another name than we do. `name` can be also at a peripheral in the chip (`WWDG1`
is `WWDG` in SVD). Other differences: `missing = true`, `access`,
`reset_value`, and `extra = ["GPIOJ"]` for what only the original has. It is
noted at the chip (peripherals), or at the block or peripheral (registers and
fields: `extra = ["I2SPR", "SR.UDR"]`, patterns are allowed: `"CR2.SADD[1-9]"`).
Array of fields numbered from another number in the original has also `first`:
`name = "MR", first = 0`. Field which has the number of its register (`TEIF2` in
`C2ISR`) has `name = "TEIFx"`. When all registers of a block have a prefix in the
original, it is only once at the block: `prefix = "FDCAN_"`. Other notes used for
bigger differences (`otg_h7`):

- `name` at a peripheral is a list when the original divides it to more of them:
  `name = ["OTG1_HS_GLOBAL", "OTG1_HS_HOST", ...]`.
- The same `name` at more peripherals when the original has them as one:
  `name = "SYSCFG_COMP_OPAMP"` at `SYSCFG`, `COMP` and `OPAMP` of F303. Registers are
  divided by our base addresses, all its interrupts belong to the first one. When one of
  ours has the same name as the original (`ADC` of F072), it has the note, too.
- `address_offset = { HCCHAR12 = 0x678 }` at the block: wrong addresses of
  registers in the original.
- `name = "DFSDMx_CR1", address_offset = 0xA0, step = 4` at a register: also its
  name is another one, and an array has another distance (`dfsdm_v1`).
- `missing = ["DIEPCTL8"]` at the block: only some registers of an array are
  missing.

When the original has many systematic differences, they can be rules for more
registers and fields, at the block, or at the peripheral when only one instance
has them. Keys are patterns of our `REGISTER` or `REGISTER.FIELD` (wildcards don't
match the dot), values are the ones of the original:

```toml
# tim_v2, access is from lcd_v1
[[original]]
svd = ["STM32L476"]
missing = ["CR1.UIFREMAP", "CR2.OIS[56]"]
width = { "CCR?.CCR?" = 16 }
access = { CLR = "read-write" }
reset_value = { ARR = 0, OR2 = 0 }
name = { "CCR?.CCR?" = "CCR*_L", "CCMR?_OUTPUT.OC?M_3" = ["OC*M_BIT3", "OC*M_2"] }
```

`access` of a register is also for its fields, `name` has the same `*` as rules for
headers below.

When only one revision of the MCU has another reset value than the manual, it is
noted at the register with `measured` instead of `svd`, and `tools/measure.py`
knows it is not an error:
`{ measured = "DEV_ID 0x450, REV_ID 0x1003", reset_value = 0x2100 }`. A field
which that revision doesn't have (by a trial write) has `missing = true` there,
or `width` when it has less bits.

Differences from CMSIS headers have `header` (patterns of file names without
`.h`) instead of `svd`. One set of macros in a header is shared by all instances
and most differences are systematic, so these notes are only at the block, as
rules for more registers and fields, never at a register or a field:

```toml
# exti_h7
[[original]]
header = ["stm32h743xx"]
missing = ["CPUEMR1.MR19"]
extra = ["CPUEMR3.EM81"]
bits = { "D3PMR1.MR25" = { lsb = 24 } }
name = { "CPUIMR?.MR*" = "IM*", "CPUEMR?.MR*" = "EM*" }
```

- Keys are patterns of our `REGISTER` or `REGISTER.FIELD`, only `extra` and
  `mask` have the name from the header. `*` in the new name is the text of the
  next `*` or `?` in the last part of the pattern: `MR5` is `IM5`. The new name
  can be a list.
- `mask` are fields with a wrong mask in the header, `[23]` in a pattern is one
  of these characters.
- `access` is a list of registers with another access in the header.
- Notes about a header of ARM are at the core table and at core blocks. A
  peripheral which only the header has is there with its name: `TPIU.*`.
- Constant which only the header has is in `extra`, too: `"EXTICR?.EXTI*.PE"`.
- Interrupts are at the chip as `irq.NAME`, also `unused`: macros without any
  register. All names are in upper case there (`irq.DMA?_STR?`).
- Blocks which include another one take over its notes, but own `original`
  replaces them, as any other list.

Open questions:

- Constants shared by more fields. ST SVD files have no usable
  names (`B_0x0`, `B_0x1`, ...), only descriptions, names come from the manual,
  stm32-rs or stm32-data.
- Differences between revisions of one MCU (H743 REV_ID 0x1003 has `RCC.ICSCR`,
  newer ones `HSICFGR` and `CSICFGR`, `ADC.CR.BOOST` has 1 or 2 bits, only
  revision V has scatter-gather DMA in `USB1_OTG_HS`), a chip table doesn't know
  the revision. Only other reset values can be noted (`measured`).
- Features with a value (number of channels of TIM or DMA). Now it is another
  block with other `count` (`dmamux_h7_d3`).
- Versioning of the format and of the package.

## Rules for data

- Nothing is merged "approximately" without a decision. A difference between
  variants is a naming difference, a vendor error, an optional feature, or a
  different block. Decide which one, don't hide it.
- Every decision needs evidence: `ref` to the reference manual section (e.g.
  `RM0433 50.11.3`). When it is only a guess from SVD files, mark it
  `unverified`. Never invent a manual reference.
- Reset values are verified in the manual, or measured on a real MCU (then the
  evidence is the MCU and its revision, not `ref`): `measured = "DEV_ID 0x415,
  REV_ID 0x1007"` at the peripheral in chip table.
- Manuals, datasheets and errata are in `../_doc/stm32/` (PDF and extracted text,
  e.g. `RM0433_H743.txt`), out of all repositories. Manuals of ARM are in
  `../_doc/arm/`: architectures `DDI0419E` (ARMv6-M), `DDI0403E` (ARMv7-M) and
  `DDI0553B.z` (ARMv8-M), cores `DDI0432C` (M0), `DDI0484C` (M0+),
  `100165_0201_02` (M3), `100166_0001_04` (M4), `DDI0489F` (M7 r1p2),
  `100230_0100_08` (M33) and `101051_0101_03` (M55). They are copyrighted by ST and
  ARM, never commit them.
- Descriptions are not copied from the manuals, they are copyrighted, too.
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

- Format: overlapping fields, overlapping registers not marked as alternatives,
  field outside of register, unknown block or feature, include cycle, name of
  register, field or constant which is not in upper case, constant
  `<FIELD>_<VALUE>` equal to a field, combination of features without variant,
  `write_action` at something read-only or at a register where no field uses it.
- Comparison: SVD exported from our data against the vendor original, with a
  report of all differences per chip, including access, reset values and
  constants. Each difference must be intended: covered by a note in
  `original`, the rest is reported. `write_action` is compared only when the
  original has it, ST never does.
- The same with CMSIS headers (`tools/header.py`), when the header of the chip is
  available.
- Memories and requests: overlap of memories, sectors which don't agree with the size,
  request of an unknown peripheral, channel which doesn't exist, number which doesn't fit
  into its field, constants of one field both in the block and in the chip. Sum of RAM of
  each chip must agree with `docs/ram.toml`, or with `_RAM_BY_MANUAL` of the matrix
  (`tests/test_memory.py`).
- Pins: number of a function in a port without `AFRL` or `AFRH`, pattern in `missing` which
  matches nothing, function in a table which no chip uses (a test, it is an unknown name).

## Automatic import of other MCUs

Decided (2026-12-25):

- MCUs which are available for measuring are done by hand: verified in the
  manual and measured.
- All others are imported automatically, without measuring and without a check
  of each one in the manual. Errors are accepted, they are fixed one by one when
  somebody finds them.

How `tools/importer.py` does it:

1. One CMSIS header is one MCU. SVD file can be shared by more of them.
2. Each peripheral is compared with the ones of chips described by hand
   (references, imported chips are never used). SVD of the MCU is compared with
   SVD of the reference and header with header, not with our data, so errors which
   both of them have cancel out. The third source is the version of the peripheral
   in `STM32_open_pin_data`.
3. The nearest reference gives the block. Features are changed by votes: SVD and
   header say whether registers and fields of a feature are new or missing. A
   header of the same series is trusted more than SVD, which can be for another MCU.
4. Block which differs too much isn't used (`Proposal.is_usable`). The peripheral
   is then only in the comment of the chip, and the chip is `incomplete`.
5. Interrupts, number of priority bits, FPU and MPU are from the header, DEV_ID and
   ports of GPIO from `STM32_open_pin_data`. Reset values, DMA requests and triggers
   are the ones of the reference, the last two only in the same series and without
   peripherals which the MCU doesn't have. Reset values are of the peripheral with the
   same name, when the reference doesn't have it (GPIOJ), the most common ones of the
   block there. Another block than the one of the reference keeps its own values. Reset
   values in SVD are not used, most of the ones which differ were errors. DMA requests
   which differ from the reference are by manuals in `docs/import/dma_requests.toml`, for
   groups of MCUs, no other source has them.
6. A combination of features without a variant is an error of the reader, such chip
   isn't written. The variant is added by hand, with a comment that it is only in
   imported chips. A whole block can be added in the same way: its name must start with
   the one of the reference (`rtc_v2_l1_cat1` for `rtc_v2_l1`), and it is used only in
   the same series, when the header confirms at least a half of what is different in it
   (F401 doesn't have over-drive of `pwr_f4_f42x`). Peripheral which no reference of the
   same series has (CRYP, HASH, AES, DSI, FMC, DFSDM, FMPI2C of F4) can't be compared, its
   block and features are in `_BLOCKS_WITHOUT_REFERENCE` by the manual. What sources have wrong is
   in `_BLOCKS_BY_MANUAL`, `_FEATURES_BY_MANUAL`, `_VALUES_BY_MANUAL` (constants which
   depend on the chip), `_RESET_VALUES_BY_MANUAL` and
   `_DEV_ID_BY_MANUAL` of the tool, old SVD files which are replaced by the one of the
   same silicon in `_NEWER_SVD`.
7. Another series is used only when the own one doesn't have a similar peripheral.
8. Registers and fields which the block has, but only the header of the reference has
   them, are in a comment at the peripheral: `# not in the header: ...`. The MCU probably
   doesn't have them (274 peripherals in 38 blocks, mostly lines of EXTI, groups of TSC
   and channels of DFSDM). It is a list of what to review, not a proof.
9. Chip with the same DEV_ID as another imported one includes it and has only what
   differs, when it is at most a half of the whole table. The smallest one of the group is
   the base. The tool always makes the whole table first and verifies that the reader gets
   the same chip from the short one, otherwise it writes the whole one. All chips of the
   group are imported together.
   - `devices`, `imported`, `incomplete` and `svd` are always written, so a review of
     the base says nothing about the others.
   - Change by hand in a base is valid also for the chips which include it, until they are
     imported again: then they have what the tool says, as a difference from the base.
   - Chips described by hand are never the base, their memories, vendor values and
     `measured` would be taken over, too.
10. Memories and vendor values are by manuals and datasheets in
   `docs/import/memories.toml`: groups of MCUs with what differs from a chip described by
   hand. The tool leaves out codes of FLASH size, masters of DMA and packets of USB which
   the MCU doesn't have. Each imported MCU must be there (a test), so a new series starts
   by adding its groups.
11. Of clocks only the limit of the core is imported, from `STM32_open_pin_data`. It agrees
   with `RCC_MAX_FREQUENCY` in headers of F4, other series don't have it there. Limits of
   buses, voltage scales and wait states are only in manuals, they are not imported yet.
12. What differs between instances of one MCU isn't in types of headers and SVD mostly has all
   of them the same. I2S of SPI is by the macro `IS_I2S_ALL_INSTANCE` of the header, it agrees
   with all chips described by hand. Port has `AFRL` and `AFRH` when some of its pins has a
   function with a number other than 0. Macros of ports (`IS_GPIO_AF_INSTANCE`,
   `IS_GPIO_LOCK_INSTANCE`) are not used, they disagree with DS9773 and with measured F303.
13. Pins are by `STM32_open_pin_data`. In a new series its chips are first imported without
   them, then `tools/pins.py` writes the tables, then the import is run again.

The result of `--check` (2026-12-26, 10 chips, each hidden from the others): for 323
peripherals which block is in another chip, the block is right for 94 % and also its
features for 78 %. When two sources agree and none is against it (`is_sure`), 96 % of
175 are right. Wrong ones are mostly what only the manual says (SMBus of I2C2, `TRGO` of
TIM6). 19 peripherals have a wrong reset value and 35 wrong interrupts.

MCUs with the same silicon (F318 and F301, F328 and F303x8, L443 and L433, ...) must have
the same blocks. In 54 compared pairs of such or closely related MCUs, blocks and features
of peripherals which both have differ only in 14 cases: no PVD in 1.8 V versions, backup
registers of L100, PCROP and banks of L1, 7 bits of data in USART1 of F070x6.

The first wave (F0, F3, F4, L1 and L4 with SVD, 82 MCUs): all 4 034 peripherals have a
block, so all these chips are complete. L4+ needs SVD first. New blocks of other series
are drafted by `tools/draft.py`, then the importer is run again.

DMA requests of all imported MCUs were compared with stm32-data. Except of names these are
the only differences, our data have what the manual says:

- F373 and F378: `TIM19_UP` is at channels 1 and 4 of DMA1 (RM0313 table 23 and its
  figure), stm32-data has `TIM19_CH4` at channel 1.
- F302xC, F302xE, L451, L452 and L462 have only one channel of DAC and L45x and L46x only
  two filters of DFSDM, stm32-data has requests of the others, too.
- Small L4: SAI1 is also at channels 6 and 7 of DMA1 (RM0394 table 45), stm32-data doesn't
  have it. It has `TIM5_COM` of L47x to L4Ax, but TIM5 has no such event.
- RM0386 has `I2S2EXT_RX` and `I2S3EXT_RX` at streams 4 and 5 of DMA1, all other manuals
  have `TX` there.

Memories of all imported MCUs agree with CMSIS headers (base addresses, ends of FLASH and
EEPROM, unique ID), nothing of it was measured. What is doubtful or not visible in data:

- Calibrations of ADC are by drivers of ST (`stm32*xx_ll_adc.h`) where the datasheet isn't
  available. The second one of the temperature sensor is at 130 °C in all L4 except of L47x
  and L48x (110 °C). F070 has the ones of the driver, but no unique ID: RM0360 doesn't
  have it.
- F373: RM0313 29.3 has 2 x 16 bits in a word of the USB packet memory, its 29.6.2 and the
  driver have 1 x 16 bits, our data too.
- F42x, F43x, F46x and F47x with 1 MB of FLASH have one bank, as after delivery. With the
  option bit `DB1M` they have two banks with other sectors.
- L1 with suffix X (Cat.6) has a hole in FLASH between banks, 0x08030000 to 0x0803FFFF.
- Sizes of RAM of L100 with suffix A and of L1 with suffix X are by datasheets,
  `STM32_open_pin_data` has the ones of older versions. It doesn't have CCM of F303xE and
  F398, RM0316 does.
- SRAM2 of small L4 is only at 0x10000000. It is probably also after SRAM1, but RM0394
  doesn't say it.

Pins of 26 chips were compared with tables of alternate functions in 23 datasheets, the header
of each table says with which ones. 15 of 30 tables have no datasheet here (F042, F303x8, F373,
small F4, F42x, F446, L100xC, and L4 except of L47x). Peripheral and number of each function
were compared with macros `GPIO_AFx_*` of HAL drivers in all series except of H7. What is left:

- CubeMX has `EVENTOUT` at PC13 to PC15 and PI8 of F405 to F417, DS8626 doesn't, our data
  neither.
- `PF6` of L1 has `TIM5_CH1` and `TIM5_ETR`, its AF table in the datasheet only `TIM5_ETR`, the
  table of pins both. The same with `DCMI_D8` at `PH6` of F469 and F479.
- CAN of F048 and F078: CMSIS headers have it, so our chips too. `STM32_open_pin_data` doesn't,
  and the pages of these MCUs at st.com have no CAN, so its pins are missing. RM0091 doesn't
  say it.
- HAL drivers don't have some macros (`AF0` of small F0, `AF8` of COMP in small F3, inputs of
  TIM1 and TIM8 from COMP in L4), it isn't evidence against our data.

Sources contradict each other about L41x to L46x (RM0394 Rev 5), none of it is measured:

- LPTIM of L41x: the manual has `CFGR2`, the header has `OR` and HAL uses it, SVD has
  both. Our data have `OR`.
- Reset value of `RCC.APB2SMENR` in the text doesn't agree with its bits, our data have
  the one of the register map. Bits which only L45x and L46x have are added to reset values
  of all `SMENR` registers.
- `RTC.CALR.LPCAL` of L41x is at bit 21 in SVD, the manual and the header have bit 12.
- Pins in pull-up and pull-down registers of PWR of L432 and L442 are by the header.

Differences from our reviewed data of H743 (10 357 fields, 2 068 reset values;
some of them are our decisions about names, not errors):

| | missing | extra | name | width | access | reset value |
|---|---|---|---|---|---|---|
| SVD only | 3 689 | 263 | 500 | 102 | 503 | 84 |
| SVD and manual | 22 | 169 | 233 | 18 | 112 | 58 |

Most of missing fields are color tables of DMA2D and USB OTG, which SVD has
divided to more peripherals. The rules were tuned on the same data, so other
MCUs will be worse.

DFSDM and HRTIM are not in the table, drafts of them are useless: SVD has all
addresses of DFSDM wrong, so its chapter in the manual isn't recognized, and
HRTIM is divided to 7 peripherals with relative addresses in the manual. Both
have a solution in other sources:

- Only 4 of 43 SVD files with DFSDM (F769, F778, F779, H743) have the wrong
  addresses. It is the case for rule 2, the minority of a group is wrong.
- But MDIOS has wrong addresses of data registers in 26 of 32 SVD files (F7 and
  most of H7), only H7R/S and N6 have them right. Manuals of H743, H745, H7A3
  and H723 agree with the MCU. So the majority of SVD files alone must not win,
  they are copies of one source and have only one vote (rule 3).
- The same with RAMECC (`M2FECR` at 0x58) and AXI (`TARG7_FN_MOD_ISS_BM` at
  0x800C): all SVD files of H7 which have them (not H7R/S and H7P) are wrong.
- `tools/manual.py` doesn't read numbers of arrays from "where x = 1 to 7" and
  from "0x20 * x", they are in AXI and RAMECC of all manuals of H7.
- `stm32-data-generated` has the version and block of each instance
  (`data/chips/*.json`: `"kind": "dfsdm", "version": "v1", "block":
  "DFSDM_8CH_4FLT_TRG5_ADC"`), 565 blocks for 1 778 devices. It can give the
  groups for rule 2, and also interrupts and triggers. Its registers of DFSDM
  are the same as our reviewed ones (names not compared). Its HRTIM doesn't have
  counters, periods and compare registers, so a missing register isn't a vote.

CMSIS headers against our reviewed data of H743:

- Of 6 457 fields (each once per block) the header has 96.1 % at the same bits,
  SVD 95.5 %. But their errors are different: only 116 fields (1.8 %) are in none
  of them. Of 4 027 registers the header has 98.0 % at the same address, SVD
  68.6 % (DFSDM, color tables, JPEG, ...).
- The header has right what SVD has wrong: addresses of DFSDM, MDIOS, RAMECC and
  AXI, numbers of interrupts. All its constants which we have too (250 with the
  same name) have the same values. It says nothing about access, nearly all
  registers are `__IO`.
- It has its own errors: `FLASH.CRCCRx.ALL_BANK` at bit 22, `EXTI.D3PMR1.MR25` at
  bit 24, `DMAREQ_ID` with 8 bits, `FMC.SDCMR.MRD` with 13 bits, `AXI`
  `TARG7_FN_MOD_LB` (all of them disproved by trial writes), masks of
  `DMA2D.OCOLR`, missing parts of OTG.
- One type is shared by all instances (`TIM_TypeDef`), so the header doesn't say
  what TIM6 doesn't have. SVD and the manual must say it.
- It found 3 errors of ours, two of them are errors of RM0433: `FDCAN.XIDFC.LSE`
  has 7 bits and `OTG.DVBUSPULSE.DVBUSP` 12 bits (trial writes), and interrupt
  149 (`WKUP`) had no peripheral.
- Header of F407 has a wrong position of `ETH.PTPTSSR.TSSO` and `TSTTR` (bits 4
  and 5, they are at 0 and 1), and no `PTPPPSCR`.
- All differences have notes: 1 069 of H743 (773 are only names), 195 of F407, 575 of
  L476, 383 of F303xC, 264 of L152xE, 365 of F072, 277 of F031 and 282, 284 and 350 of
  F030x6, x8 and xC. Most names follow a few rules (`MR*` is `IM*`, no number of the bank
  in FLASH), so notes at blocks and at the chip are enough for all of them.

COMP, OPAMP, CEC, CRS and JPEG are not in the table either. `tools/draft.py` and
`tools/manual.py` don't recognize registers of OPAMP (`OPAMP1_CSR`, the number
is in the prefix) and tables of JPEG (`JPEG_QMEMx_y`, two numbers).

RM0487 (Rev 3, STM32U3) contradicts itself in which MCU has a peripheral, so its
table of addresses alone isn't evidence that an MCU has it:

- The table has one column for U356 and U366, with AES, SAES and CCB, but only U366
  has them: chapters 31, 33 and 34 apply only to U366, U385 and U3C5. CMSIS
  headers and `STM32_open_pin_data` of ST agree with the chapters.
- The note in chapter 3 has them only in U385 and U3C5, U366 is missing there.
- The table (table 4) has also ADF1 for U356 and U366, but chapter 28 and the note
  at `ADF1EN` of RCC say that only U375, U385, U3B5 and U3C5 have it. Headers and
  `STM32_open_pin_data` agree with the chapter.
- The same with DLYBSD1: it is the delay block of SDMMC1, which U356 and U366 don't
  have, and it isn't in their headers. Chapter 22 doesn't say which MCU has it.
- PKA of U356, U375 and U3B5 is limited to ECDSA verification (36.3). Their
  headers have it, `STM32_open_pin_data` of U356 and U375 doesn't.
- U335 and U345 are not in RM0487 at all, and no other manual or datasheet of them
  was found (2026-12-26). By CMSIS headers and `STM32_open_pin_data`, which agree,
  both have HASH and RNG, only U345 has AES, and none of them has SAES, CCB or
  PKA. Their sizes of RAM and FLASH are also only from these two sources, so all
  of it is to be verified when the manual is available.
- The only peripheral of U335 and U345 in which both sources differ is `OPAMP2`:
  the headers have it, `STM32_open_pin_data` has neither it nor its pins in any of
  33 files, although it has them for U356 and U385. It probably doesn't exist
  there (`unverified`).

RM0432 (Rev 9, STM32L4+) has the same problem, its tables of addresses are shared
by L4R and L4S (table 1) and by L4P5 and L4Q5 (table 2). Datasheets (DS12023,
DS12024, DS12903, DS12902), CMSIS headers and `STM32_open_pin_data` agree:

- AES is in both tables, but only L4S5, L4S7, L4S9 and L4Q5 have it.
- HASH is in both tables, but L4R5, L4R7 and L4R9 don't have it.
- PKA is only in L4Q5, although the title of chapter 36 says L4P5 and L4Q5.
- DS12903 (L4P5) has AES and PKA in its table of current consumption, but not in the
  one of features.

## Update from vendor

1. Update the archive (`svd-stm32`) with new vendor files.
2. Script compares the **old original with the new original**. What the vendor
   didn't change is not reviewed again, even when our data differ from it. The
   old one is given by `data/stm32/sources.toml`: pack, version and commit of
   the archive from which each series was imported.
3. Script assigns peripherals which match a known block exactly (also access,
   reset values and constants, which `tools/variants.py` doesn't compare yet),
   creates the chip table and proposes `include` by the most similar chip.
4. Script lists the rest with the nearest block and differences. Claude or a
   human decides, following the rules above.
5. Checks, update of `sources.toml`, then review of `git diff` by the user.

Scripts do everything deterministic, Claude only the ambiguous rest.

## Related repositories

Checked out next to this one (`../`). Repositories of others, used only as a
source of data, are in `../_sources/`, new ones belong there too:

| repository | role |
|---|---|
| `svd-stm32` | archive of original ST SVD files (213 files in `svd/<SERIES>/`), `tools/update.py` downloads them from the ST pack server |
| `svd-cortexm` | archive of ARM CMSIS_6 headers `core_cm*.h` (`cmsis/`). ARM has no usable SVD of cores |
| `_sources/cmsis-device-h7`, `-f0`, `-f1`, `-f3`, `-f4`, `-g4`, `-l1`, `-l4` | CMSIS device headers of ST from GitHub (Apache-2.0), for comparison and import |
| `_sources/STM32_open_pin_data` | XML files of STM32CubeMX from GitHub (BSD-3-Clause): version of each peripheral, pins, DEV_ID, sizes of memories |
| `_sources/stm32f0xx-hal-driver`, `f1xx`, `f3xx`, `f4xx`, `g4xx`, `l1xx`, `l4xx` | HAL and LL drivers of ST from GitHub (BSD-3-Clause): numbers of DMA requests and triggers, not used yet |
| `pyswd` | SWD debugger in Python, consumer. Branch `v2-port` reads SVD packages through entry point group `cortexm.svd`, no such package exists any more, to be switched to this package |
| `io` | C++ register library, consumer. `gen/stm32_regs.py` generates headers `<kind>_<version>.hpp` from embassy stm32-data, to be switched to this data |

Archives (`svd-*`) hold only unchanged originals, their source, version and
license, the download script, and `devices.json` (facts extracted from the
pack description: device -> core, SVD, access port; `Dfpu`, `Dmpu` and `Dtz`
are to be added). No patches, no builds, not on PyPI.

Missing in `svd-stm32`: STM32L4+ (pack `stm32l4plusxx_dfp`), chips from newer
packs (H543/H553, U335/U345).

Other sources worth importing once: [stm32-rs](https://github.com/stm32-rs/stm32-rs)
(enumerated values, fixes) and
[stm32-data](https://github.com/embassy-rs/stm32-data) (same idea as this
project, useful for comparison of block versions). `stm32-rs` and
`stm32-data-generated` are checked out in `../_sources/`. The generated one
doesn't have any license, so it is only for comparison, nothing is copied from it.

Licenses: our own work (code, format, fixes, own descriptions) is MIT. Data is
derived from ST and ARM files, keep their notices: each data file says in its
header where it comes from and under which license, e.g.
`SPDX-License-Identifier: Apache-2.0 AND MIT`, and that it was changed. Texts
of these licenses are in `LICENSES/`, a license of another vendor must be added
there and to `license` in `pyproject.toml`.

- ST SVD files: Apache-2.0 in the header of each file (211 of 213), STM32H7P
  files without a header are under BSD-3-Clause of their pack.
- CMSIS headers: Apache-2.0.
- Rest of most ST packs (`.pdsc`, headers, flash algorithms) is under SLA0044,
  which forbids open source terms: never commit these files, not even into the
  archives.

## Next step

Pilot on STM32F407 and STM32L476, whole path: blocks -> chip tables -> exported
SVD -> comparison with originals -> measuring on MCU -> `.hpp` for io. It
verifies the format before other peripherals are imported.

1. GPIO: `gpio_v2`, both chips are done and measured. SVD of L476 has 9 wrong
   reset values (copied from F4), F407 has a wrong `GPIOA.OSPEEDR` and not
   existing GPIOJ and GPIOK. Names of fields are verified: ST has two sets of them
   (`MODER0` and `MODE0`), we use the newer one. Remaining is `.hpp` for io.
2. SPI: F407 has generation 1 (`spi_v1`), L476 generation 2 (`spi_v2`), both
   are done and measured. SVD has wrong `CR2` (L476), wrong `I2SPR` and not
   existing I2S registers in SPI1 (F407). Names of fields are verified, `SR.FRE` is
   `TIFRFE` only in SVD. Remaining is `.hpp` for io.
3. STM32H743: GPIO and SPI (`spi_v3`) are done and measured. SVD has 31 wrong
   reset values of GPIO, wrong access of some SPI fields and not existing I2S
   in SPI4 to SPI6. The board is connected with `--under-reset`. Remaining is
   the same as for F407 and L476.
4. All peripherals of STM32H743, by their usefulness. They cover most of other
   series.
   - done and measured: RCC (`rcc_h7`), PWR (`pwr_h7`). SVD has wrong reset
     values of `CR` and of all `LPENR` registers. Verified in RM0433.
     Measuring shows an expected difference in `PWR.CR3` (reset only by power
     on).
   - done and measured: FLASH (`flash_h7`), SYSCFG (`syscfg_h7`), EXTI
     (`exti_h7`), USART and UART (`usart_v3`), LPUART (`lpuart_v3`, includes
     `usart_v3`). Verified in RM0433. SVD has wrong access of FLASH registers,
     `SYSCFG.UR3.BOOT_ADD1` in the other half, no `SYSCFG.CFGR`,
     `EXTI.D3PCR3H.PCS88` at other bits (by the manual only, not measured), and
     synchronous and smartcard bits in UART.
   - done and measured: DMA (`dma_v1`), BDMA (`bdma_h7`), DMAMUX1 (`dmamux_h7`)
     and DMAMUX2 (`dmamux_h7_d3`). Verified in RM0433. SVD has interrupts of
     DMA1 streams 2 to 6 at DMA2, `SxCR.TRBUFF` as `ACK` and not at all in
     `S0CR`, and wrong access of flags and of registers which clear them. All
     registers of BDMA and DMAMUX are 0 after reset, the same as when their
     clock is off, so measuring them says less than for DMA.
   - done and measured: TIM (`tim_v2` and blocks for each kind of timer, which
     include it), I2C (`i2c_v2`), ADC (`adc_h7`, `adc_common_h7`). Verified in
     RM0433. SVD has TIM12 to TIM14 as a copy of TIM2 without interrupts, TIM3
     and TIM4 as 32 bit, wrong reset values of `ARR`, `AF1` and `AF2`, 8 bits
     of `RCR.REP` instead of 16. In ADC it has wrong reset values of `CR`,
     `CFGR`, `LTR1` and all `HTR`, `AWD3CH` shifted by one bit, only a half of
     `DR.RDATA`, and no `SMP0` and `LDORDY`. `DR`, `JDR`, `CDR` and `RXDR` are
     not measured, reading changes the state. Triggers of ADC and TIM are
     without names yet.
   - done and measured: RTC (`rtc_v2`), WWDG (`wwdg_v2`), IWDG (`iwdg_v2`),
     LPTIM (`lptim_v1`), CRC (`crc_v3`), RNG (`rng_v1`), HSEM (`hsem_h7`), DAC
     (`dac_h7`). Verified in RM0433. SVD has 2 bits of `WWDG.CFR.WDGTB` instead
     of 3, 3 bits of `DAC.CR.TSEL` instead of 4, 8 bits of `HSEM`
     `MASTERID` instead of 4, `HSEM.ICR` as read-only, DAC without interrupt,
     encoder bits in LPTIM3 to LPTIM5 and `CFGR2` in LPTIM4 and LPTIM5.
     Measuring always shows a difference in `WWDG1.CR`, and sometimes in
     `WWDG1.SR`: the counter runs as soon as it has a clock (RM0433 44.3.4).
   - Reading of `HSEM.RLRx` locks the semaphore and reading of `LPTIM.CNT` can
     reset the counter, SVD doesn't say it (`read_action`).
   - done and measured: FDCAN (`fdcan_h7`) and its clock calibration unit
     (`fdcan_ccu_h7`), QUADSPI (`quadspi_v1`), SDMMC (`sdmmc_v2`), DLYB
     (`dlyb_v1`). Verified in RM0433. SVD has nearly all reset values of FDCAN
     0, many of its registers as read-only (`DBTP`, `IR`, `IE`, ...), TTCAN
     registers also in FDCAN2, no `F0OM` and `F1OM`, `QUADSPI.CR.DMAEN` which H7
     doesn't have, no `QUADSPI.CCR.FRCM`, only one `SDMMC.FIFOR`, `VER` and `ID`
     of SDMMC which are 0, and interrupt of SDMMC2 at SDMMC1.
   - RM0433 has wrong reset values of `FDCAN1.TURCF`, `FDCAN1.TURNA` and
     `FDCAN_CCU.CCFG`, its own text agrees with the measured ones.
   - done and measured: USB OTG (`otg_h7`), one block for `USB1_OTG_HS` and
     `USB2_OTG_FS`. Verified in RM0433. SVD has it as 4 peripherals, wrong
     addresses of channels 12 to 15 and of some registers of endpoints 6 and 7,
     no endpoint 8, no `DOEPDMAx`, `HCINTx.BNA`, `GINTSTS.RSTDET` and others,
     and interrupt of OTG_FS at OTG_HS.
   - RM0433 has wrong reset values of FIFO sizes (`DIEPTXFx`, `HNPTXFSIZ`,
     `DTXFSTSx`), they don't agree with its `GRXFSIZ` and `HPTXFSIZ`. Our data
     have the measured ones. Registers of host mode are not measured, after
     reset the core is in device mode and `GUSBCFG.FHMOD` alone doesn't change
     it (tried).
   - done and measured: ETH (`eth_h7`). Verified in RM0433. SVD has it as 3
     peripherals, no `MACHWF0R`, `MACHWF3R` and `MACCSRSWCR`, wrong reset values
     of `MACCR`, `MAC1USTCR`, `MACTSCR` and `DMASBMR`, wrong access of `DMAMR`,
     and status bits as read-only, although they can be cleared by writing.
     Measuring always shows a difference in `DMAMR.SWR`, the reset waits for
     clocks from PHY.
   - Revision Y of H743 has an older IP of ETH (`MACVR` 0x41) than the manual
     (0x42), SVD describes the older one. Trial writes: revision Y doesn't have
     `RWTU` and `ARBS`, but it has `LPITCSE`, `INTM` with 2 bits and
     `AV8021ASMEN`, and `MACARPAR` is at 0x210 as in the manual, not at 0xAE0
     (SVD).
   - `TXPIE` and `DXPIE` of SPI are `rs` in RM0433, but writing 0 disables them
     (trial writes), so they don't have `write_action`.
   - done and measured: MDMA (`mdma_v1`), DMA2D (`dma2d_h7`), FMC (`fmc_h7`),
     LTDC (`ltdc_v1`). Verified in RM0433. SVD has channel numbers in names of
     MDMA fields, wrong `LTDC.AWCR.AAW` (`AAV`), width of `SSCR.HSW` and reset
     values of `LxCACR`, and no color tables of DMA2D.
   - Access to LTDC without the pixel clock stops the MCU (ES0392 2.13.1), so it
     (and everything by `'.*'`) is measured only with PLL3:
     `--set 0x58024440=0x1F010280 --set 0x58024400=0x10000001`
   - Revision Y has an older DMA2D than the manual, without `LOM`, `SB` and modes
     with fixed color, and with 14 bits of line offsets (trial writes). SVD
     describes this one.
   - done and measured: SAI (`sai_h7`), DCMI (`dcmi_v1`). Verified in RM0433. SVD
     has `SAIEN` as `SAIXEN` and 4 bits of `MCKDIV` instead of 6. `xFRCR.FSDEF`
     is read-only in SVD and in the manual, but it can be written (trial
     write). SAI2 and SAI3 have registers of PDM too (trial writes), although
     the manual has PDM only in SAI1 and SAI4, so our data don't have them.
   - done and measured: DFSDM (`dfsdm_v1`), HRTIM (`hrtim_v1`). Verified in
     RM0433. SVD has wrong addresses of all registers of DFSDM (trial writes
     agree with the manual) and wrong reset values of `ISR`, `JCHGR`, `EXMAX`
     and `EXMIN`. HRTIM is 7 peripherals in SVD, with a DLL which H7 doesn't
     have, `EECR3` as a copy of `EECR2`, only one `BDTxUPR` of 5, no `TIMxCR.TAU`,
     `O1CPY`, `O2CPY` and `BMTRGR.EEV7`, and wrong reset values of periods.
   - Some fields are only in the first channel or filter of DFSDM, or not in the
     own timer of HRTIM (`TIMACR.TAU`). Arrays have the same fields in all their
     registers, so it is only in descriptions.
   - done and measured: COMP (`comp_h7`), OPAMP (`opamp_h7`), CEC (`cec_v2`), CRS
     (`crs_h7`), JPEG (`jpeg_v1`). Verified in RM0433. SVD has no `VP_SEL` in
     OPAMP2, `TRIMLP*` instead of `TRIMHS*`, `CRS.CR.SWSYNC` as read-only and no
     tables of JPEG.
   - Registers `HUFFMINx_y` of JPEG have 25 bits each (trial writes), the manual
     has 32, 32, 32 and 4 of the same 100 bits. Only `CONFR1` to `CONFR7` need
     `JCEN`, tables don't.
   - `JPEG.CR.IDMAEN` and `ODMAEN` and bits 31:11 of `COMP12.OR` are in SVD and
     they can be written, but the manual has them reserved, so our data don't
     have them.
   - Reading of `CEC.RXDR` doesn't clear `RXBR` by the manual, only writing 1
     does, so it doesn't have `read_action`.
   - done and measured: MDIOS (`mdios_v1`), SPDIFRX (`spdifrx_h7`), SWPMI
     (`swpmi_v1`), VREFBUF (`vrefbuf_h7`). Verified in RM0433. SVD has wrong
     addresses of all data registers of MDIOS (trial writes agree with the
     manual), and `CR.CKSEN`, `CR.CKSBKPEN`, `VERR`, `IDR` and `SIDR` of SPDIFRX,
     which H743 doesn't have (trial writes).
   - Revision Y doesn't load `VREFBUF.CCR.TRIM` after reset (ES0392 2.11.3), it is
     0 there. `ENVR` was not tried, it would drive the VREF+ pin.
   - done and measured: AXI (`axi_h7`), DBGMCU (`dbgmcu_h7`). Verified in RM0433.
     SVD has 4 as the reset value of all AXI registers and a wrong address of
     `TARG7_FN_MOD_ISS_BM`.
   - `DBGMCU.CR` has bits of D2 and D3 in SVD, but not in the manual. All bits of
     DBGMCU can be written, so a trial write says nothing. Tested by losing SRAM1
     in DStandby: bits of D2 do nothing, bits of D1 keep D2 powered, too.
   - done, not measured: RAMECC (`ramecc_h7`, `ramecc_h7_d3`), revision Y doesn't
     have it. Its registers can't be written and no error is detected when RAM
     with random content is read. SVD has wrong addresses of `MxFECR`.
   - The chip table is complete, so it isn't `incomplete` any more. RCC doesn't
     have bits of CRYP and HASH, which only H750 and H753 have.
   - The board is a Nucleo devkit. Measuring of everything (`'.*'`, with PLL3 for
     LTDC) shows only 4 expected differences: `PWR.CR3`, `WWDG1.CR`, `WWDG1.SR`
     and `ETH.DMAMR`.
   - compared with the CMSIS header, see
     [Automatic import](#automatic-import-of-other-mcus). Some bits can be
     written, although the manual has them reserved, so our data don't have them:
     `MDMA.CxTBR.TSEL` has 8 bits, `LTDC.LxWVPCR` 12 bits, `DCMI.CR` bit 12,
     `OTG.GINTMSK` bit 17. `SYSCFG` has a register at 0x304 (`UR1` in the
     header).
   - done and measured: Cortex-M7 core (`arm/cores/cm7`, 14 blocks): NVIC, SCB
     with caches and TCM, SYSTICK, MPU, FPU, DCB, ERRBNK, ITM, DWT, FPB, ETM, CTI,
     PPB_ROM and the rest of SCS (`SCNSCB`). Written by PM0253 and RM0433 60.5.3
     and 60.6. Debug components were compared with RM0433 by `tools/manual.py`,
     the rest with a manual only by reading. All differences from `core_cm7.h` of
     CMSIS 6.4.0 have notes. What ST doesn't describe is by manuals of ARM:
     DDI0489F (Cortex-M7 r1p2: `ACTLR`, ERRBNK, values of `ID_*`, `MVFR*` and SCS
     identification) and DDI0403E (ARMv7-M: DCB, `DFSR`, `SHPR3.PRI_12`).
   - `core_cm7.h` has the same bits in `IEBR` and `DEBR`, but the data cache has
     another layout, and it has a reserved bit `ACTLR.DISMCYCINT`. PM0253 calls
     `CACR.ECCDIS` by its old name `ECCEN`.
   - Values of `ID_*`, `MVFR*` and SCS identification of r1p2 are valid also for
     r1p1 of H743, only `ID_MMFR0` differs (TCM). CTI is at 0xE0043000 (RM0433
     table 629), at 0xE0042000 (figure 841 and DDI0489F) is nothing. ETM and CTI can
     be accessed without clocks enabled in `DBGMCU.CR`.
   - RM0433 has wrong values of `ETM.IDR0`, `IDR3`, `IDR4`, `IDR5`, `IDR8`, `IDR13`,
     `CONFIG`, `SSCS0`, `AUTHSTAT` and of `CTI.PIDR2`. Manuals of H745, H7A3 and
     H723 have the same values of ETM. PM0253 has `NVIC.IABR` as writable.
   - `SYSTICK.CALIB` of revision Y is 0x4000493E, RM0433 has 0x3E8. Our data have
     the value of the manual, newer revisions were not measured.
   - System reset and NRST don't change DWT, ITM, FPB, ETM and CTI, so breakpoints
     and watchpoints of a debugger stay there. What reset does with `DEMCR` was not
     measured, pyswd writes it during reset.
   - `tools/measure.py` doesn't count read-only registers as errors, so ID
     registers must be compared by reading its output.
   - Debug components of the system (RM0433 60.5: ROM tables of ST, TSG, system
     CTI, funnels, ETF, TPIU, SWO) are not described. TPIU at 0xE0040000 is not
     in the core table, H7 has its own one at another address.
5. Other cores of STM32, all differences from headers `core_cm*.h` of CMSIS 6.4.0
   have notes. M1, M23, M35P, M52 and M85 are not described, no MCU in the archive
   `svd-stm32` has them.
   - done and measured: `cm0` on STM32F072, `cm3` on STM32L152 (r2p0), `cm4` on
     STM32F303, F407 and L476. What was different is in comments of core tables.
     PPB_ROM of all these MCUs has the identification of ST with DEV_ID.
   - done, not measured: `cm0plus`, `cm33`, `cm55`. No board with them is
     available.
   - `SCB.ID_ISAR0` of Cortex-M4 is 0x01101110 on all three MCUs, its manual has
     0x01141110.
   - ITM and ETM of measured M3 and M4 are locked also for a debugger (`LSR` is 3),
     it must write 0xC5ACCE55 to `LAR` first. On H743 they are not.
   - DDI0419E and DDI0553B.z have only registers of the architecture. What is
     specific for a core (`ACTLR`, ID registers, sizes of units) is in its manual.
   - Manual of M55 has two reset values of `MEMSYSCTL.PFCR` (0x61 and 0x165 by its
     fields), manual of M33 has no entry of TPIU in its ROM table.
   - `core_cm33.h` has a wrong address of `DIB.DDEVTYPE`, `core_cm55.h` has masks of
     `ERRBNK` and `PMU` which can't be used or are wrong.
   - ETM of M4, M33 and M55, MTB of M0+ and M33, and PMC-100 of M55 are not
     described, they have own manuals. Non-secure copies of SCS (0xE002E000) are
     only in comments, it will be solved together with `secure_offset`.
   - Vendor can leave out more than our `features` say (DWT, ITM, BPU, caches of
     M55), only what differs in STM32 is there.
   - TODO: test of cores in QEMU, also in CI (`qemu-system-arm`, memory can be read
     and written by its GDB server). It has M0, M3, M4, M7, M33, M55 and M85, not
     M0+, and only NVIC, SCB, SysTick, MPU, FPU, SAU and RAS, no debug components.
     It isn't evidence of hardware: ID registers of its M4 are of M3 (7 of 13 differ
     from the measured ones). More useful for tests of headers in io.
6. All peripherals of STM32L476 are done and measured (REV_ID 0x1007), verified in
   RM0351, all differences from SVD and from the CMSIS header have notes. Blocks
   which differ from H7 only a little include its block (`dac_l4`, `fmc_l4`,
   `otg_fs_l4`, ...).
   - Measured by
     `... -m tools.measure STM32L476 '.*' --set 0x40021058=0x10000000 --set
     0x40007004=0x700`: OTG_FS reads as 0 without `PWR.CR2.USV`, and PWR needs its
     clock first. Only `WWDG.CR` and `WWDG.SR` differ, the counter runs.
   - SVD describes L49x and an older version of some peripherals: it has CRS,
     DCMI, AES, and bits of CAN2, I2C4, GPIOI, HSI48 and others, which L476 doesn't
     have. It has old timers (TIM15 as TIM16, no `UIFREMAP`, `BKF`, channels 5 and
     6), only 8 channels and 4 endpoints of OTG_FS with another `GCCFG`, synchronous
     and smartcard bits in UART4 and UART5, and wrong reset values of FMC, SAI and
     others.
   - The manual is for L49x and L4Ax, too. What L476 doesn't have is often only in a
     table of features: `ADC.CFGR.DFSDMCFG` and `ADC.SMPR1.SMPPLUS` were in our
     data until the header (which doesn't have them) was compared. Trial writes
     agree. This is a trap for the automatic import.
   - TIM15 to TIM17 don't have `BDTR.BKF`, H743 has it (feature `bkf`, found by
     `tools/manual.py` and confirmed by trial writes).
   - Some bits can be written, although the manual has them reserved, so our data
     don't have them: `QUADSPI.CR.DFM`, `SYSCFG.MEMRMP` bit 3, `ETRSEL` of TIM4 and
     TIM5, encoder interrupts of LPTIM2, bits of the high speed OTG.
   - RM0351 has wrong reset values of `USART.ISR` (bit 25 is `TCBGT` of L49x) and of
     some registers of OTG_FS, our data have the measured ones.
   - Mailboxes and filters of CAN are random after reset. `CAN1.MSR` depends on the
     pin RX.
   - Registers of option bytes and FIREWALL were only read, writing them could
     lock the MCU. `VREFBUF.CSR.ENVR` was not tried, it would drive the VREF+ pin.
7. All peripherals of STM32F407 are done and measured (REV_ID 0x1001), verified in
   RM0090, all differences from SVD and from the CMSIS header have notes. Blocks with
   suffix `_f4` are for this MCU, other F4 were not verified yet.
   - Measured by `... -m tools.measure STM32F407 '.*' --under-reset`. Only `WWDG.CR`
     and `WWDG.SR` differ, the counter runs. `CAN.MSR` depends on the pin RX, with a
     pull-up it is as in the manual.
   - RM0090 is for F42x and F43x, too. CRYP and HASH are only in F415 and F417.
   - SVD has Ethernet and both USB OTG as 4 peripherals each, `MACDBGR` with fields of
     `MMCCR` and `PTPPPSCR` with fields of `PTPTSSR`, shifted bits of `MACFFR`, wrong
     addresses of `DIEPTXF3` to `DIEPTXF5` of OTG_HS and of `BWTR3` and `BWTR4` of
     FSMC, channels and endpoints which OTG_HS doesn't have, old reset values of OTG,
     and interrupt of FPU at RNG.
   - `DMABMR.SR` of Ethernet stays 1 until the MAC has a clock from PHY. Flags of
     `PTPTSSR` were found with a clock made by the pull of PA1 (RMII reference
     clock), so Ethernet can be tested without PHY.
   - Don't write `HPRE` of `RCC.CFGR` in trials, ST-Link lost the connection. It was
     recovered with `--under-reset`.
8. All peripherals of STM32F303xB and xC are done and measured (REV_ID 0x1003), verified
   in RM0316, all differences from SVD and from the CMSIS header have notes. Blocks with
   suffix `_f3` are for this MCU, other F3 were not verified yet.
   - The name STM32F303 is shared by three different MCUs: x6 and x8 (DEV_ID 0x438), xB
     and xC (0x422), xD and xE (0x446). There is one SVD file for all of them and it
     describes xD and xE, so it has I2C3, SPI4, TIM20, FMC, GPIOG and GPIOH too. CMSIS has
     a header for each of them. The other two are not described.
   - Measured by `... -m tools.measure STM32F303xC '.*'`. Only `WWDG.CR` and `WWDG.SR`
     differ (the counter runs) and `CAN.MSR`, which depends on the pin RX.
   - `SYSCFG.RCR` (protection of CCM RAM) is cleared only by power off, not by a system
     reset (ES0204 2.2.5, measured), so it differs after trial writes.
   - SVD has SYSCFG, COMP and OPAMP as one peripheral, wrong addresses of `IMR2` to `PR2`
     of EXTI and of `OR` of TIM1 and TIM8, reset values of `ARR` of all timers, of
     `ADC.CR`, `TR2` and `TR3`, of GPIOA and GPIOB, TIM2 with 16 bits, `RQR` and `ICR` of
     USART with a wrong access, and no `RCC.CFGR.PLLSRC` as xB and xC have it.
   - RM0316 has a wrong reset value of `EXTI.IMR2` (0xFFFFFFFC, measured 0xC) and of
     `USART.ISR` (0x020000C0, measured 0xC0).
   - USART doesn't have `CR1.M1` and `CR3.UCESM`, only xD and xE do (trial writes).
   - Some bits can be written, although the manual has them reserved, so our data don't
     have them: `ADC.CFGR` bit 15, `ADC.SMPR1` bits of channel 0, `CC2DE` of TIM15,
     `COMDE` of TIM16. TIM20, I2C3 and SPI4 read 0, GPIOG, GPIOH and FMC end with bus
     error.
9. All peripherals of STM32L152xE are done and measured (DEV_ID 0x437, REV_ID 0x1000),
   verified in RM0038, all differences from SVD and from the CMSIS header have notes. New
   blocks have suffix `_l1`, the rest is shared with F4, F3 and L4.
   - The name STM32L152 is shared by more different MCUs, RM0038 calls them categories:
     x6, x8 and xB (Cat.1, DEV_ID 0x416), the same with suffix A (Cat.2, 0x429), xC (Cat.3,
     0x427), xD (Cat.4, 0x436) and xE (Cat.5, 0x437). There is one SVD file for all of
     them, CMSIS has a header for each. Only xE is described, what other ones don't have
     is in comments and features of blocks.
   - Measured by `... -m tools.measure STM32L152xE '.*'`. Only `WWDG.CR` and `WWDG.SR`
     differ, the counter runs.
   - RM0038 has reset values of `RCC.*LPENR` only for smaller MCUs, our data have the
     measured ones. It has `SMCR.OCCS` in TIM5, which can't be written (trial write),
     `SWIER` with 23 lines and 24 work.
   - SVD has TIM9 without `CCER` and external trigger, TIM2 and TIM3 without `OR`, TIM5 with
     16 bits, wrong reset values of `ARR` of all timers, no `BRR` of GPIO,
     no `WRPR4`, sampling times and lines of EXTI as one field, and FSMC, SDIO and AES,
     which xE doesn't have.
   - Some bits can be written, although the manual has them reserved or only in Cat.4, so
     our data don't have them: the third amplifier in OPAMP and COMP, FSMC, SDIO and AES in
     RCC, bits 15:6 of `SYSCFG.PMC`, bits 14:1 of `OR` of TIM2 and TIM3.
   - Registers of FLASH were only read, writing them could change option bytes.
   - Errata is ES0242, ES0224 is for Cat.2.
10. All peripherals of STM32F072 are done and measured (DEV_ID 0x448, REV_ID 0x2001),
   verified in RM0091, all differences from SVD and from the CMSIS header have notes. New
   blocks have suffix `_f0`, the rest is shared with F3, F4, L1 and L4.
   - SVD file `STM32F0x2` is shared with F042 and F048, which have less peripherals and
     are not described. Variants with name `f07x` are not verified on other F0.
   - Measured by `... -m tools.measure STM32F072 '.*'`. Only `WWDG.CR` and `WWDG.SR`
     differ, the counter runs. `CAN.MSR` depends on the pin RX, bit 12 of `ADC.CFGR2` is
     always 1, although the manual has it reserved with 0.
   - Instances of one peripheral differ (tables 86 and 104 of RM0091, trial writes agree):
     I2C2 has no SMBus and wake up, USART3 and USART4 have only the basic and synchronous
     mode, `LCKR` is only in GPIOA and GPIOB.
   - SVD has all USART and I2C the same, `LCKR` in all ports, SYSCFG with COMP and ADC with
     its common register as one peripheral, an older layout of `CEC.CFGR` and `ADC.CFGR2`,
     28 filters of CAN with reset values 0, `CRC.INIT` at a wrong address and no
     `CRC.POL`, RTC without the wake up timer and tamper 3, TSC with 6 groups, TIM2 with 16
     bits, no lines 20 to 22 and 31 of EXTI, no clock enable of GPIOE, and only the
     interrupt of channel 1 of DMA.
   - RM0091 has a wrong reset value of `USART.ISR` (0x020000C0, measured 0xC0), and
     `TIM1.CCER.CC4NP` reserved, but it can be written and RM0090 describes it.
   - Some bits can be written, although the manual has them reserved, so our data don't
     have them: `CR3.UCESM` of USART1 and USART2, `OPM` of TIM14, `TI1S` and `COMDE` of
     TIM15, `COMDE` of TIM16 and TIM17, `OCxCE` of TIM14 to TIM17, FMP of PA9 and PA10.
   - GPIOF has only pins 0 to 10 and its `AFRL` and `AFRH` can't be written.
   - Option bytes were only read. Levels of `PWR.CR.PLS` are only in the datasheet (DS9826).
   - Errata is ES0223. `CAN.MCR.TTCM` must stay 0, the time triggered mode isn't supported
     (2.14.1), and `LCKR` bits 7:0 lock also bits 15:8 of `OTYPER` (2.2.2).
11. All peripherals of STM32F031 and STM32F030 are done, **not measured**, no board is
   available. By RM0091 (F031), RM0360 (F030), datasheets DocID025743 and DS9773, SVD files
   `STM32F0x1` and `STM32F0x0` and CMSIS headers, all differences have notes. New blocks have
   suffix `_f03` (both of them) or `_f030`.
   - The name STM32F030 is shared by three different MCUs: x4 and x6 (DEV_ID 0x444), x8
     (0x440) and xC (0x442). There is one SVD file for all of them and for F070, CMSIS has a
     header for each. STM32F031 has DEV_ID 0x444, too, so probably it is the same silicon as
     STM32F030x6.
   - F031 doesn't have wake up timer and tamper 3 of RTC, `CRC.POL`, 7 bits of data in USART
     and pins WKUP3 to WKUP8. F030 also doesn't have PVD, VBAT, backup registers of RTC,
     I2S, wake up from Stop mode by I2C and USART, smartcard, IrDA and LIN. F030xC has the
     wake up timer and `DMA1.CSELR` instead of remaps in SYSCFG.
   - Errata is ES0236 (F031) and ES0219 (F030), both have the same problem of `LCKR` and
     `OTYPER` as F072.
   - To be tested on a board, sources contradict each other or are doubtful:
     - all reset values by `... -m tools.measure STM32F030x6 '.*'`, mainly `USART.ISR` (the
       manual has 0x020000C0, our data 0xC0 as measured on F072), `EXTI.IMR` and
       `ADC.CFGR2` (bit 12 is always 1 on F072)
     - TIM7 of F030xC: RM0360 has its bits in RCC and its interrupt only for F070xB
     - `SYSCFG.CFGR1.I2C2_FMP` of F030xC: it is in RM0360 9.1.1, not in its table 68 and in
       the header, our data don't have it
     - `ISR.TEACK` and `ISR.REACK` of USART in F030: only in the header
     - `CR2` of TIM6 and TIM7 in F030: only in the header and SVD
     - GPIOD of F030x6: only in the header
     - `AFRL` and `AFRH` of GPIOC and GPIOD in F030xC: in RM0360 8.1, not in its register
       map
     - pins WKUP of F031, wake up lines 23 and 25 of EXTI in F030
     - whether F030x6 has what only F031 should have (TIM2, PVD, backup registers, I2S)
     - unique ID and `TS_CAL2` of F030: neither RM0360 nor DS9773 has them, F031 does
12. Memories, vendor values, DMA requests, names of triggers and limits of clocks of all 10
   chips are done by manuals and datasheets, nothing of it was measured. Base addresses, unique IDs and sizes
   of FLASH agree with CMSIS headers. What isn't known or is missing:
   - H743: SRAM1 to SRAM3 are probably also at 0x10000000, but only the CMSIS header says it.
     RM0399 has it for the Cortex-M4 of H745. Reading is enough to test it.
   - H743: SDMMC1 has two more triggers of MDMA (end of command and of buffer, RM0433 table
     477), but the table of triggers doesn't have their numbers.
   - F072: RM0091 has channel 4 for `TIM1_CH3` in the description of `TIM1_DMA_RMP`, tables
     29 and 30 have channel 5, as RM0360. Our data have 5.
   - L476: triggers 3 to 5 of DFSDM (`JEXTSEL`) differ by the filter. An array of registers
     has only one set of constants, so they are only in a comment.
   - What is connected to `ITRx` of timers and to channels of ADC, and events of HRTIM
     (tables 310, 314 and 315 of RM0433) have no names yet.
   - `FLASH.ACR.WRHIGHFREQ` of H743 is only a number, its meaning depends on the voltage
     scale, too. It is in `clocks.flash`.
   - H743: limits of buses are of revision V. DS12110 doesn't have them for revision Y, only
     the ones of PLL, which agree with the core.
   - L152: RM0038 table 13 has 4.2 and 8 MHz for wait states of range 3, DS10002 table 4 and
     the figure in RM0038 5.1.5 have 2.1 and 4.2 MHz. Our data have the lower ones.
   - `ETH.DMACSR.RWT` of H743 has `rw` in all manuals, other flags of the register have
     `rc_w1`. Its `write_action` is only a guess, it is the only `unverified = true`.
   - `RCC.AHB3RSTR.CPURST` of H743 is only in the text of RM0433 (8.4.3), its position is by
     RM0468.

The hardest will be TIM, ADC and RCC (RCC is different on almost every series).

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
- CI: `tests.yml` on push, `publish.yml` on push of a tag (trusted publishing,
  environment `pypi`).
- Version is only the tag (setuptools-scm): `v`, date and number of the release on that
  day, without leading zeros. Tag `v2026.12.26.0` is version `2026.12.26.0`, 5 January is
  `v2027.1.5.0`. The commit must be in `main`.
  Released version can't be replaced, a fix is another number.
- Who can release is in settings of the repository (ruleset of tags, reviewers of the
  environment), not in the workflow: it is taken from the tagged commit. Actions in
  `publish.yml` are pinned to commits.
- Code, comments and documentation in English.
