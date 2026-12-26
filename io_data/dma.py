"""DMA requests of a chip: which channel can serve which peripheral (TOML)

Requests are at the peripheral which selects them (DMA, or its multiplexer):

    USART1_TX = 42                  number, it is valid for all channels
    USART1_TX = { 7 = 4 }           channel 7 with number 4
    TIM1_CH3 = { 6 = [0, 6] }       channel 6 with number 0 or 6
    SPI1_RX = { 2 = true }          always at channel 2
    TIM16_UP = { 3 = "A=CH3, B=X" } channel 3 when fields of SYSCFG are set
"""

import dataclasses

from io_data.common import DataError, name_list, split

# peripheral with the fields which move requests to other channels
_REMAP = 'SYSCFG'


@dataclasses.dataclass(frozen=True)
class Setting:
    """Value of a field which is needed for a route

    Register and field are names of single ones, without x of arrays.
    """
    peripheral: str
    register: str
    field: str
    address: int
    lsb: int
    width: int
    value: int


@dataclasses.dataclass(frozen=True)
class Route:
    """Request of a peripheral at one channel (or stream) of DMA

    Value is the number of the request, None when the channel doesn't select
    it. Settings are all fields which must be set, also the one with value.
    """
    request: str
    dma: str
    channel: int
    value: int | None = None
    settings: tuple = ()


def _numbers(peripheral):
    """Numbers of channels of a DMA or a multiplexer"""
    for register in peripheral.registers:
        if register.name == peripheral.block.channels:
            return [number for number, _ in register.positions]
    return []


def _selection(peripheral, channel, value, where):
    """Setting of the field with the number of request of one channel"""
    names = (peripheral.block.request or '.').split('.')
    for register in peripheral.registers:
        if register.name != names[0]:
            continue
        for field in register.fields:
            if field.name != names[1]:
                continue
            if value >> field.width:
                raise DataError(f"{where}: number doesn't fit into field")
            # one of them is the array of channels
            if register.positions:
                index = [
                    number for number, _ in register.positions].index(channel)
                register = register.elements()[index]
                name, lsb = field.name, field.lsb
            else:
                index = [
                    number for number, _ in field.positions].index(channel)
                name, lsb = field.expand()[index]
            return Setting(
                peripheral.name, register.name, name,
                peripheral.base + register.address_offset, lsb, field.width,
                value)
    raise DataError(f"{where}: {peripheral.name} doesn't select requests")


def _remap(peripherals, text, where):
    """Settings by text: FIELD=CONSTANT, FIELD=CONSTANT"""
    settings = []
    for part in text.split(','):
        name, _, constant = part.strip().partition('=')
        found = [
            Setting(
                _REMAP, register.name, field.name,
                peripherals[_REMAP].base + register.address_offset, field.lsb,
                field.width, value.value)
            for register in (
                peripherals[_REMAP].registers if _REMAP in peripherals else ())
            for field in register.fields if field.name == name
            for value in field.values if value.name == constant]
        if len(found) != 1:
            raise DataError(f"{where}: unknown setting '{part.strip()}'")
        settings += found
    return tuple(settings)


def _routes(request, channel, target, item, peripheral, peripherals, where):
    """Routes of one request at one channel, item can be a list of them"""
    result = []
    for value in item if isinstance(item, list) else [item]:
        if value is True:
            settings, value = (), None
        elif isinstance(value, str):
            settings, value = _remap(peripherals, value, where), None
        elif type(value) is int and value >= 0:
            settings = (_selection(peripheral, channel, value, where),)
        else:
            raise DataError(f"{where}: wrong value '{value}'")
        result.append(Route(request, *target, value, settings))
    return result


def _targets(peripheral, table, peripherals, where):
    """Dict {channel: (DMA, its channel)}

    Channels of a multiplexer are divided to its outputs in their order.
    """
    channels = _numbers(peripheral)
    if not channels:
        raise DataError(f"{where}: {peripheral.block.name} has no 'channels'")
    if 'outputs' not in table:
        return {number: (peripheral.name, number) for number in channels}
    targets = []
    for name in name_list(table, 'outputs', where):
        if name not in peripherals or not _numbers(peripherals[name]):
            raise DataError(f"{where}: '{name}' in 'outputs' is not a DMA")
        targets += [(name, number) for number in _numbers(peripherals[name])]
    if len(targets) != len(channels):
        raise DataError(
            f"{where}: 'outputs' have another number of channels")
    return dict(zip(channels, targets))


def is_common(table):
    """All requests have only numbers which are valid for all channels"""
    return all(type(item) is int for item in table.get('requests', {}).values())


def _belongs(request, peripherals):
    return any(
        request == name or request.startswith(f'{name}_')
        for name in peripherals)


def parse_routes(name, table, peripherals, incomplete, where):
    """List of routes from the table of one DMA or multiplexer"""
    peripheral = peripherals[name]
    targets = _targets(peripheral, table, peripherals, where)
    _, requests = split(table.get('requests', {}), (), f"{where}.requests")
    routes = []
    for request, item in requests.items():
        place = f"{where}.{request}"
        if not incomplete and not _belongs(request, peripherals):
            raise DataError(f"{place}: request of unknown peripheral")
        if type(item) is int:
            item = {str(channel): item for channel in targets}
        if not isinstance(item, dict) or not item:
            raise DataError(f"{place}: number or table of channels expected")
        for channel, value in item.items():
            if not channel.isdecimal() or int(channel) not in targets:
                raise DataError(f"{place}: unknown channel '{channel}'")
            routes += _routes(
                request, int(channel), targets[int(channel)], value,
                peripheral, peripherals, place)
    if len(set(routes)) != len(routes):
        raise DataError(f"{where}: the same request twice")
    return routes
