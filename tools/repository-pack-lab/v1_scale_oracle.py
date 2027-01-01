"""Project an immutable, locally generated Pack v1 set for the scale comparison."""

import hashlib
from pathlib import Path
import struct

from v1_pack_verifier import InvalidPack, verify


def project(root: Path, pack_count: int) -> dict:
    """Hash verified descriptors and their ordinal-ordered locations in PackId order."""
    if type(pack_count) is not int or not 1 <= pack_count <= 1024:
        raise ValueError("Expected 1 to 1024 packs")

    # Read only the ordering key up front. Confirm it against each verified pack.
    paths = {}
    for number in range(pack_count):
        path = root / f"{number}.pack"
        with path.open("rb") as source:
            source.seek(16)
            pack_id = source.read(32)
        if len(pack_id) != 32 or pack_id in paths:
            raise InvalidPack("Short or duplicate PackId")
        paths[pack_id] = path

    digest = hashlib.sha256()
    locations = physical = decoded = zstd = 0
    for pack_id in sorted(paths):
        with paths[pack_id].open("rb") as source:
            pack = verify(source)
        d = pack.descriptor
        if d.pack_id != pack_id:
            raise InvalidPack("PackId changed during projection")
        digest.update(d.pack_id)
        digest.update(d.digest)
        digest.update(struct.pack("<HQI", d.suite, d.physical, d.count))
        physical += d.physical
        locations += d.count
        for frame in pack.frames:
            digest.update(frame.chunk_id)
            digest.update(struct.pack("<IQIIIH", frame.ordinal, frame.offset, frame.raw,
                                      frame.stored, frame.crc, frame.encoding))
            decoded += frame.raw
            zstd += frame.encoding == 1
        del pack  # Release this frame map before verifying the next pack.

    return dict(mapSha256=digest.hexdigest(), packs=pack_count, locations=locations,
                physicalBytes=physical, decodedBytes=decoded, zstdFrames=zstd)
