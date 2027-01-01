"""Inspect Zstandard FSE tables, sequence extents and explicit match distances.

RFC 8878 §§3.1.1.3, 4.1 and 4.2.1.2. Skip literal contents and length
values. compression.zstd handles all content decoding.
"""


class SequenceError(ValueError):
    """Malformed compressed block metadata."""


def _stream_bits(data):
    """Count useful bits before the end marker, or -1 if it is missing."""
    if not data or not data[-1]:
        return -1
    return (len(data) - 1) * 8 + data[-1].bit_length() - 1


class _Bits:
    """Little-endian fields. Probability tables run forward, sequence bits backward."""

    def __init__(self, data: memoryview, reverse=False):
        self.data = data
        self.reverse = reverse
        self.position = _stream_bits(data) if reverse else 0
        if self.position < 0:
            raise SequenceError("Missing sequence end marker")

    def take(self, width):
        if not width:
            return 0
        start = self.position - width if self.reverse else self.position
        end = start + width
        if start < 0 or end > len(self.data) * 8:
            raise SequenceError("Short sequence bitstream")
        self.position = start if self.reverse else end
        field = int.from_bytes(self.data[start // 8:(end + 7) // 8], "little")
        return (field >> (start % 8)) & ((1 << width) - 1)


def _states(precision, weights):
    """Build the bounded FSE transitions (symbol, number of bits, base)."""
    size = 1 << precision
    if sum(map(abs, weights)) != size:
        raise SequenceError("Invalid FSE total")
    rare = [symbol for symbol, weight in enumerate(weights) if weight == -1]
    normal = (symbol for symbol, weight in enumerate(weights) for _ in range(weight))
    stride = size // 2 + size // 8 + 3
    spread = [None] * (size - len(rare)) + rare[::-1]
    for i in range(size):
        position = (i * stride) % size
        if spread[position] is None:
            spread[position] = next(normal)
    # Number each symbol's cells starting at its frequency. Shifting that
    # number into [size, 2*size) yields the interval for the next state.
    ranks = list(map(abs, weights))
    states = []
    for symbol in spread:
        rank = ranks[symbol]
        width = precision + 1 - rank.bit_length()
        states.append((symbol, width, (rank << width) - size))
        ranks[symbol] += 1
    return states


# RFC 8878 §3.1.1.3.2.2, literal lengths, offsets, match lengths.
_DEFAULT = (
    _states(6, (4, 3) + (2,) * 11 + (1,) * 3 + (2,) * 9 + (3, 2) + (1,) * 5 + (-1,) * 4),
    _states(5, (1,) * 6 + (2,) * 3 + (1,) * 15 + (-1,) * 5),
    _states(6, (1, 4, 3) + (2,) * 6 + (1,) * 37 + (-1,) * 7),
)
_LL = (0,) * 16 + (1,) * 4 + (2, 2, 3, 3, 4) + tuple(range(6, 17))
_ML = (0,) * 32 + (1,) * 4 + (2, 2, 3, 3, 4, 4, 5) + tuple(range(7, 17))
_SYMBOLS = (len(_LL), 32, len(_ML))


def _distribution(data, symbols, max_precision):
    """Read one bounded probability description, leaving any trailing stream intact."""
    bits = _Bits(data)
    precision = 5 + bits.take(4)
    if precision > max_precision:
        raise SequenceError("Invalid FSE table precision")
    weights = []
    remaining = 1 << precision
    while remaining:
        if len(weights) >= symbols:
            raise SequenceError("Too many FSE symbols")
        # Values 0..remaining+1. The lowest 'short' values occupy one
        # fewer bit than the rest (RFC 8878 §4.1.1, Table 20).
        width = (remaining + 1).bit_length()
        short = (1 << width) - remaining - 2
        value = bits.take(width - 1)
        if value >= short and bits.take(1):
            value += (1 << (width - 1)) - short
        weight = value - 1
        remaining -= abs(weight)
        weights.append(weight)
        if weight == 0:
            while True:
                zeros = bits.take(2)
                if len(weights) + zeros >= symbols:
                    raise SequenceError("Too many FSE symbols")
                weights.extend([0] * zeros)
                if zeros != 3:
                    break
    if sum(weight != 0 for weight in weights) < 2:
        raise SequenceError("FSE distribution needs two or more symbols")
    return precision, weights, data[(bits.position + 7) // 8:]


def _huffman_header(literals):
    """Bound the tree description to this literals section, never the sequences."""
    if not literals:
        raise SequenceError("Missing Huffman tree header")
    header = literals[0]
    # Direct weights use two nibbles per byte. Either representation
    # must leave at least one byte for a Huffman-coded literal stream.
    size = header if header < 128 else (header - 127 + 1) // 2
    if 1 + size >= len(literals):
        raise SequenceError("Short Huffman literals")
    if header < 128:
        # Weights are 0..11. Their FSE stream has two interleaved initial
        # states, then its own overflow termination rule handled by libzstd.
        precision, _, stream = _distribution(literals[1:1 + size], 12, 6)
        if _stream_bits(stream) < 2 * precision:
            raise SequenceError("Missing Huffman weight states")


def sequence_header(block, decoded_size):
    """Check the literals extent and locate the sequence metadata."""
    if not block:
        raise SequenceError("Missing literals header")
    kind = block[0] & 3
    form = (block[0] >> 2) & 3
    size = ((1, 2, 1, 3) if kind < 2 else (3, 3, 4, 5))[form]
    header = int.from_bytes(block[:size], "little")
    if kind < 2:
        regenerated = header >> (3 if size == 1 else 4)
        content = 1 if kind else regenerated
    else:
        width = (size * 8 - 4) // 2
        regenerated = (header >> 4) & ((1 << width) - 1)
        content = header >> (4 + width)
    data = block[size + content:]
    if not data:
        raise SequenceError("Missing sequence header")
    if kind == 2:
        _huffman_header(block[size:size + content])
    n = data[0]
    width = 1 if n < 128 else 2 if n < 255 else 3
    if len(data) < width:
        raise SequenceError("Missing sequence count")
    if width == 2:
        n = (n - 128) * 256 + data[1]
    elif width == 3:
        n = 0x7f00 + int.from_bytes(data[1:3], "little")
    data = data[width:]
    if n == 0:
        if data:
            raise SequenceError("Trailing bytes after zero sequence count")
        if decoded_size != regenerated:
            raise SequenceError("Incorrect literals-only block length")
    elif not data or 3 * n > decoded_size - regenerated:  # every match emits at least 3 bytes
        raise SequenceError("Impossible sequence count")
    elif data[0] & 3:
        raise SequenceError("Reserved sequence mode bits")
    return n, data


class SequenceTables:
    """One frame. Only compressed blocks with sequences update these tables."""

    def __init__(self):
        self.tables = [None] * 3

    def max_distance(self, block: memoryview, decoded_size: int) -> int:
        count, data = sequence_header(block, decoded_size)
        if not count:
            return 0
        modes = data[0]
        data = data[1:]
        for alphabet in range(3):
            mode = (modes >> (6 - 2 * alphabet)) & 3
            if mode == 0:
                self.tables[alphabet] = _DEFAULT[alphabet]
            elif mode == 1:
                if not data or data[0] >= _SYMBOLS[alphabet]:
                    raise SequenceError("Invalid repeated symbol")
                self.tables[alphabet] = [(data[0], 0, 0)]
                data = data[1:]
            elif mode == 2:
                precision, weights, data = _distribution(data, _SYMBOLS[alphabet], (9, 8, 9)[alphabet])
                self.tables[alphabet] = _states(precision, weights)
            elif self.tables[alphabet] is None:
                raise SequenceError("Missing prior sequence table")

        bits = _Bits(data, reverse=True)
        states = [table[bits.take(len(table).bit_length() - 1)] for table in self.tables]
        maximum = 0
        for i in range(count):
            ll, offset, ml = (state[0] for state in states)
            value = (1 << offset) + bits.take(offset)
            # Values 1..3 reuse or decrement earlier distances. Initial
            # 1/4/8 fit every explicit window, so repeats cannot raise
            # the maximum. All other distances equal Offset_Value - 3.
            maximum = max(maximum, value - 3)
            bits.position -= _ML[ml] + _LL[ll]
            if bits.position < 0:
                raise SequenceError("Short sequence bitstream")
            if i + 1 < count:
                for slot in (0, 2, 1):
                    _, width, base = states[slot]
                    states[slot] = self.tables[slot][base + bits.take(width)]
        if bits.position != 0:
            raise SequenceError("Incorrect sequence extent")
        return maximum
