# io-data

Register, peripheral and MCU data for ARM Cortex-M microcontrollers: each
peripheral is described once, MCUs refer to it.

Used by [pyswd](https://github.com/cortexm/pyswd) (SWD debugger) and
[io](https://github.com/cortexm/io) (C++ register library), SVD files for other
tools can be exported.

**Under construction**, there are data of STM32H743, STM32L476, STM32F407,
STM32F303xB/xC, STM32L152xE and STM32F072, and not measured ones of STM32F030 and
STM32F031. Other MCUs of F0, F3, F4, L1 and L4 are imported automatically. All MCUs and
their state are in the
[matrix](https://github.com/cortexm/io-data/blob/main/docs/STM32-matrix.md), design is
described in [CLAUDE.md](https://github.com/cortexm/io-data/blob/main/CLAUDE.md).

## License

Code is under MIT license. Data is derived from files of ST and ARM
(Apache-2.0, BSD-3-Clause).
