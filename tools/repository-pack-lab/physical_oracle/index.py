"""Follow the five repository pins and prove direct A against verified packs."""

from dataclasses import dataclass
from hashlib import sha256
from struct import Struct, iter_unpack, pack, unpack_from
import sys

from .packs import crc_word, mark, read, require


@dataclass(frozen=True)
class Head:
    generation: bytes
    root: bytes
    catalog: bytes
    space: bytes


@dataclass(frozen=True)
class Slot:
    level: int
    suite: int
    keys: int
    copies: int
    packs: int
    first: bytes
    last: bytes
    identity: bytes

    @property
    def size(self):
        return 96 + 62 * self.keys + 34 * self.copies + 76 * self.packs


def authenticated(path, limit, pin=None, *, exact=True):
    data = read(path, limit, exact)
    computed = sha256(memoryview(data)[:-32]).digest()
    require(data[-32:] == computed and (pin is None or pin == computed), f"Digest or pin: {path.name}")
    return data


def main_ref(directory):
    ref = authenticated(directory / "ref-main.head", 128)
    require(ref[:64] == pack("<8sHH4xQ8x32s", b"CSREF001", 1, 96, 5, sha256(b"main").digest()),
            "Expected main at G5")
    return ref[64:96]


def history(directory):
    pin = main_ref(directory)
    heads = []
    for sequence in range(5, 0, -1):
        gen = authenticated(directory / (pin.hex() + ".gen"), 192, pin)
        require(gen[:32] == pack("<8sHHH2xQ8x", b"CSREPG01", 1, 160, sequence > 1, sequence),
                "Generation sequence or header")
        heads.append(Head(pin, gen[64:96], gen[96:128], gen[128:160]))
        pin = gen[32:64]
    heads.reverse()
    require(pin == bytes(32), "Genesis parent")
    require(len({h.space for h in heads[:4]}) == 1 and heads[4].space != heads[3].space,
            "Expected a new namespace only at rebuild")
    require(heads[2].root == heads[3].root == heads[4].root, "Retained membership changed")
    return heads


def check_root(directory, pin, blocks):
    payload = authenticated(directory / (pin.hex() + ".root"), 96 + 80 * len(blocks), pin)
    require(payload[:64] == pack("<8sHH4xI44x", b"CSROOT01", 1, 64, len(blocks)), "Root dimensions")
    rows = iter_unpack("<HH32s32sQI", memoryview(payload)[64:-32])
    for row, block in zip(rows, sorted(blocks, key=lambda x: x.identity), strict=True):
        require(row == (2, 0, *block.descriptor), "Retained pack descriptor or order")


def catalog(directory, head, parent, plan, sequence, packs, locations):
    base = directory / ("idx-" + head.space.hex())
    require(base.is_dir() and not base.is_symlink(), "Index namespace")
    deltas = sequence - 1 if sequence in (2, 3) else 0
    data = authenticated(base / (head.catalog.hex() + ".gic"), 96 + 112 * plan.slot_limit(sequence),
                         head.catalog, exact=False)
    require(len(data) >= 208 and (len(data) - 96) % 112 == 0, "Catalog size")
    count = (len(data) - 96) // 112
    require(data[:64] == pack("<8sHHH2xI12x32s", b"CSIGEN01", 1, 64, parent is not None, count,
                              parent or bytes(32)), "Catalog parent or header")
    slots = [Slot(*fields) for fields in iter_unpack("<HHIII32s32s32s", memoryview(data)[64:-32])]
    require(len({s.identity for s in slots}) == count, "Duplicate segment")
    previous = b""
    for i, s in enumerate(slots):
        require(s.level == int(i >= deltas) and s.suite == 2, "Segment level or suite")
        require(0 < s.keys <= s.keys + s.copies <= plan.rows and s.copies <= 1 and
                0 < s.packs <= min(packs, s.keys + s.copies), "Segment budget")
        require(s.first == s.last if s.keys == 1 else s.first < s.last, "Segment bounds")
        if s.level == 1:
            require(previous < s.first, "Overlapping stable ranges")
            previous = s.last
    require(sum(s.keys + s.copies for s in slots) == locations and
            sum(s.copies for s in slots) == int(sequence >= 4), "Catalog location count")
    return base, slots


# LocationSort's witness serialization is independent of the GIX column order.
WITNESS = Struct("<H32s32sIQIIIH")
WORD = Struct("<I")


def segment(data, slot, allowed, coverage, witness):
    """Use one immutable image. No row objects or decoded keys escape this call."""
    n, c, p = slot.keys, slot.copies, slot.packs
    require(len(data) == slot.size and data[:64] == pack("<8sHHHHIII36x", b"CSGIDX01", 1, 64, 2, 0,
                                                       n, c, p), "Segment shape")
    view = memoryview(data)
    after_keys = 64 + 32 * n
    require(data[64:96] == slot.first and data[after_keys-32:after_keys] == slot.last, "Key fence")
    parent = unpack_from("<I", data, after_keys)[0] if c else -1
    require(parent < n, "Alternate parent ordinal")
    cursor = after_keys + 4 * c
    # The supported fixture ABIs are little endian. Avoid transposing the arrays.
    require(sys.byteorder == "little", "Little-endian fixture host required")

    def lane(code, width):
        nonlocal cursor
        end = cursor + width * (n + c)
        result = view[cursor:end].cast(code)
        cursor = end
        return result

    owners, ordinals = lane("I", 4), lane("I", 4)
    offsets, raw, stored = lane("Q", 8), lane("I", 4), lane("I", 4)
    checks, codecs = lane("I", 4), lane("H", 2)
    table = []
    for descriptor in iter_unpack("<32s32sQI", view[cursor:-32]):
        identity = descriptor[0]
        block = allowed.get(identity)
        require(block is not None and descriptor == block.descriptor and
                (not table or table[-1].identity < identity), "PackTable descriptor or order")
        table.append(block)
    used = bytearray(p)

    def visit(row, key):
        owner = owners[row]
        require(owner < p, "PackOrdinal")
        used[owner] = 1
        block = table[owner]
        ordinal = ordinals[row]
        require(ordinal < block.frames, "FrameOrdinal")
        physical = block.start + ordinal
        mark(coverage, physical)
        # Every pack starts at its first logical uint. The final physical
        # ordinal is N even though it holds the second representation of 0.
        value = 0 if ordinal == block.count else physical
        require(sha256(WORD.pack(value)).digest() == key, "Key differs from physical frame")
        require(offsets[row] == 64 + 4 * ordinal and raw[row] == stored[row] == 4 and codecs[row] == 0 and
                checks[row] == crc_word(value ^ 0xFFFFFFFF) ^ 0xFFFFFFFF, "Location fields or CRC32C")
        if witness is not None:
            witness.update(WITNESS.pack(2, key, block.identity, ordinal, offsets[row], raw[row],
                                        stored[row], checks[row], codecs[row]))
        return value

    previous = b""
    for i, (key,) in enumerate(iter_unpack("<32s", view[64:after_keys])):
        require(key > previous, "Segment key order")
        value = visit(i, key)
        if i == parent:
            require(value == 0 and owners[i] < owners[n] and visit(n, key) == 0, "Noncanonical alternate")
        previous = key
    require(all(used), "Unused PackTable row")


def projection(groups, count, ordered):
    coverage = bytearray((count + 7) // 8)
    witness = sha256() if ordered else None
    for base, slots, blocks in groups:
        allowed = {b.identity: b for b in blocks}
        for slot in slots:
            path = base / (slot.identity.hex() + ".gix")
            segment(authenticated(path, slot.size, slot.identity), slot, allowed, coverage, witness)
    require(sum(map(int.bit_count, coverage)) == count, "Incomplete physical projection")
    return witness.hexdigest() if ordered else None


def verify_index(directory, heads, plan, blocks):
    sets = []
    for seq, h in enumerate(heads, 1):
        members = blocks[:plan.count - max(0, 3 - seq)]
        check_root(directory, h.root, members)
        parent = heads[seq - 2].catalog if 2 <= seq <= 4 else None
        base, entries = catalog(directory, h, parent, plan, seq, len(members), sum(b.frames for b in members))
        if seq in (2, 3):
            # G2 and G3 each prepend exactly one single-pack L0 delta. The
            # authenticated suffix and namespace must be the same as before.
            require(entries[1:] == sets[-1][1] and entries[0].keys == members[-1].frames, "Append history")
        if seq == 4:
            deltas = sets[2][1][:2]
            compacted = set(entries)
            for slot in sets[0][1]:
                if all(delta.last < slot.first or delta.first > slot.last for delta in deltas):
                    require(slot in compacted, "Compaction changed an unaffected stable range")
        sets.append((base, entries))

    # Visit each distinct selected image once. The common suffix is authenticated
    # above. Disjoint ownership of the two deltas proves the two prefix snapshots.
    groups = [(*sets[0], blocks[:-2]), (sets[1][0], sets[1][1][:1], blocks[-2:-1]),
              (sets[2][0], sets[2][1][:1], blocks[-1:])]
    projection(groups, plan.distinct + 1, False)
    compact = projection([(*sets[3], blocks)], plan.distinct + 1, True)
    rebuilt = projection([(*sets[4], blocks)], plan.distinct + 1, True)
    require(compact == rebuilt, "Projection changed on rebuild")
    return rebuilt, [entries for _, entries in sets]
