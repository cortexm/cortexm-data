# io-data

Register, peripheral and MCU data for ARM Cortex-M microcontrollers. Vendor SVD files
repeat the same peripheral in hundreds of files, with different names and errors. Here
each peripheral is described once, in TOML, and MCUs refer to it.

Used by [pyswd](https://github.com/cortexm/pyswd) (SWD debugger) and
[io](https://github.com/cortexm/io) (C++ register library). SVD files for other tools
can be exported.

**Under construction:** the format and the Python API can still change.

## What is inside

For each MCU:

- peripherals with their addresses, registers, fields, names of values and reset values
- core peripherals (NVIC, SCB, SysTick, MPU, ...)
- interrupts, DMA requests and names of triggers
- bits which enable, reset, or freeze a peripheral in debug
- memories, sizes by the code in the name of the device, sectors of FLASH
- unique ID and calibration values
- limits of clocks, wait states of FLASH
- pins and their alternate functions

| MCUs | state |
|---|---|
| STM32H743, STM32L476, STM32F407, STM32F303xB/xC, STM32L152xE, STM32F072 | registers by reference manuals, reset values measured on a real MCU |
| STM32F030, STM32F031 | by reference manuals, not measured |
| other STM32 of F0, F3, F4, L1 and L4 | **imported automatically and not reviewed**, limits of clocks only for the core |

Only registers were measured, the rest is by manuals, datasheets and files of ST. State of
each MCU is in the
[matrix](https://github.com/cortexm/io-data/blob/main/docs/STM32-matrix.md). Reports of
errors are welcome in [issues](https://github.com/cortexm/io-data/issues).

## Installation

Python 3.13 or newer is needed, there are no other dependencies:

```
pip install mcu-io-data
```

The name on PyPI is different, because `io-data` is too similar to another project. The
command is `io-data` and the package is imported as `io_data`.

## Command line

```
io-data list                                  all MCUs
io-data chip STM32F407                        everything about one of them
io-data chip STM32F303VCT6                    the same by the name of a device
io-data svd STM32F407 -o STM32F407.svd        export of SVD
```

## Python

```python
from io_data import reader

data = reader.Data()
data.find_chips('STM32F407VGT6')        # {'STM32F407': ('G',)}, G is the size of FLASH

chip = data.chip('STM32F407')
usart = chip.peripherals['USART1']
hex(usart.base)                         # '0x40011000'
[register.name for register in usart.registers]     # ['SR', 'DR', 'BRR', ...]

chip.function_pins('USART1_TX')         # {'PA9': 7, 'PB6': 7}
chip.dma_routes('USART1_TX')            # DMA2, stream 7, CHSEL = 4
chip.linked('USART1')                   # {0x40023844: 0x10}, RCC.APB2ENR.USART1EN
chip.memories('G')['FLASH'].size        # 1048576
chip.clocks.limit('HCLK', 'SCALE1')     # 168000000
```

## Development

Data are in [io_data/data](https://github.com/cortexm/io-data/tree/main/io_data/data),
their format, tools for import and comparison, and all known differences from files of ST
are described in [CLAUDE.md](https://github.com/cortexm/io-data/blob/main/CLAUDE.md).

```
python3 -m unittest discover
```

## License

Our own work (code, format, fixes and descriptions) is under the MIT license. Data are
derived from files of STMicroelectronics and Arm under Apache-2.0 and BSD-3-Clause, and
they are changed. The header of each data file says where it comes from and which licenses
apply to it, their texts are in
[LICENSE](https://github.com/cortexm/io-data/blob/main/LICENSE) and
[LICENSES](https://github.com/cortexm/io-data/tree/main/LICENSES).

This project isn't affiliated with STMicroelectronics or Arm.
