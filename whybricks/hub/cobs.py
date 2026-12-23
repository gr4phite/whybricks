"""Message framing on serial links.

A variant of COBS that escapes 0x00, 0x01 and 0x02.
https://lego.github.io/spike-prime-docs/encoding.html
"""

DELIMITER = 0x02
HIGH_PRIORITY = 0x01
NO_DELIMITER = 0xFF
CODE_OFFSET = 2
MAX_BLOCK_SIZE = 84
XOR = 3
MAX_FRAME = 4096


def encode(data: bytes) -> bytes:
    out = bytearray()
    code_index = 0
    block = 0

    def begin_block() -> None:
        nonlocal code_index, block
        code_index = len(out)
        out.append(NO_DELIMITER)
        block = 1

    begin_block()
    for byte in data:
        if byte > DELIMITER:
            out.append(byte)
            block += 1
        if byte <= DELIMITER or block > MAX_BLOCK_SIZE:
            if byte <= DELIMITER:
                out[code_index] = byte * MAX_BLOCK_SIZE + block + CODE_OFFSET
            begin_block()
    out[code_index] = block + CODE_OFFSET

    return bytes(b ^ XOR for b in out) + bytes([DELIMITER])


def decode(frame: bytes) -> bytes:
    """Decodes a frame without its delimiter."""
    data = [b ^ XOR for b in frame.removeprefix(bytes([HIGH_PRIORITY]))]
    out = bytearray()

    def unescape(code: int) -> tuple[int | None, int]:
        if code == NO_DELIMITER:
            return None, MAX_BLOCK_SIZE + 1
        value, block = divmod(code - CODE_OFFSET, MAX_BLOCK_SIZE)
        if block == 0:
            value, block = value - 1, MAX_BLOCK_SIZE
        return value, block

    if not data:
        return b""

    value, block = unescape(data[0])
    for byte in data[1:]:
        block -= 1
        if block > 0:
            out.append(byte)
            continue
        if value is not None:
            out.append(value & 0xFF)
        value, block = unescape(byte)
    return bytes(out)


class Decoder:
    """Finds frames in a stream."""

    def __init__(self) -> None:
        self._buffer = bytearray()

    def feed(self, data: bytes) -> list[bytes]:
        self._buffer += data
        *frames, rest = bytes(self._buffer).split(bytes([DELIMITER]))
        # something that never ends is not a message
        self._buffer = bytearray(rest if len(rest) <= MAX_FRAME else b"")
        return [message for frame in frames if (message := decode(frame))]
