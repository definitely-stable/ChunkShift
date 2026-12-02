"""Retained A2.4c binary audit. Python 3.14 native zstd, no .NET or pilot driver.

Invoke only after sealed ZIP ledger audit. Uses the accepted A1b/A1e1b
independent image parsers and regenerates the source bytes for every
retained synthetic pack. Real version-stream images were deleted on runner.
"""
import hashlib
from pathlib import Path
import struct
from tempfile import TemporaryDirectory

from audit_a2_1a_evidence import require, sha, strict
from audit_a1e1b import raw_image
from audit_a1d import inspect

MIB = 1048576
SUITES = ("sha256","blake3")


def selftest_fixture():
    entropy=b"".join(hashlib.sha256(struct.pack("<i",i)).digest()
                    for i in range((65537+31)//32))[:65537]
    return [bytes(262144),entropy,bytes([17])*16385]


def fallback_fixture():
    return b"".join(hashlib.sha256(struct.pack("<Q",i)).digest() for i in range(4*MIB//32))


def check_pair(raw_path,compressed_path,suite,expected,raw_digest,compressed_digest,
               expected_keys=None,expected_geometry=None):
    raw_size,raw_keys,raw_chunks,rh=raw_image(raw_path,suite)
    comp,groups,comp_keys,comp_chunks=inspect(compressed_path,suite,"C1")
    require(rh==raw_digest and comp["Sha256"]==compressed_digest,"binary pair identity")
    require(raw_keys==comp_keys and len(raw_keys)==len(expected) and
            [raw_chunks[k] for k in raw_keys]==expected and
            [comp_chunks[k] for k in comp_keys]==expected,"binary source equality")
    require(len(groups)==len(expected) and all(len(g["members"])==1 for g in groups),"single-frame groups")
    vector=[dict(ordinal=i,key=k,raw_bytes=len(raw_chunks[k]),stored_bytes=len(g["encoded"]),
                 encoding=g["encoding"]) for i,(k,g) in enumerate(zip(raw_keys,groups))]
    if expected_keys is not None:
        require(raw_keys==expected_keys,"binary ordered keys")
    if expected_geometry is not None:
        require(vector==expected_geometry,"binary frame geometry")
    return dict(raw_bytes=raw_size,compressed_bytes=comp["Physical"],keys=raw_keys,
                encodings=[v["encoding"] for v in vector],raw_sha256=rh,compressed_sha256=comp["Sha256"])


def audit_retained(read):
    results=[]
    fixture=selftest_fixture()
    source=fallback_fixture()
    encoded={}
    with TemporaryDirectory(prefix="crc-artifact-audit-") as temp:
        root=Path(temp)
        raw=root/"source.raw";comp=root/"source.cslab2"

        def pair(raw_name,comp_name,suite,expected,rh,ch,keys=None,geometry=None):
            # Fixed temporary names only; never extract a ZIP-controlled path.
            for path,name in ((raw,raw_name),(comp,comp_name)):
                data=read(name)
                require(len(data)<=40*MIB,"retained image cap")
                path.write_bytes(data)
            return check_pair(raw,comp,suite,expected,rh,ch,keys,geometry)

        for kind in ("native","disabled"):
            prefix="selftest-"+kind+"/"
            row=strict(read(prefix+"result.json"))
            for im in row["images"]:
                suite=im["suite"]
                require(suite in SUITES,"selftest suite")
                result=pair(prefix+suite+".raw",prefix+suite+".cslab2",suite,fixture,
                            im["raw_sha256"],im["compressed_sha256"])
                require(result["raw_bytes"]==im["raw_bytes"] and
                        result["compressed_bytes"]==im["compressed_bytes"] and
                        set(result["encodings"])=={0,1},"mixed-encoding control")
                require(encoded.setdefault(suite,result["compressed_sha256"])==
                        result["compressed_sha256"],"native/disabled encoded equality")
                results.append(dict(kind=kind,suite=suite,**result))

        for suite in SUITES:
            tag="incompressible-half-"+suite+"-p0"
            plan=strict(read(tag+".plan.json"))
            report=strict(read(tag+".prepared.json"))
            require(sha(source)==plan["SourceSha256"],"fallback source identity")
            frames=plan["Frames"]
            chunks=[]
            for f in frames:
                off,n=f["Offset"],f["Length"]
                require(type(off) is int and type(n) is int and
                        0<n<=262144 and 0<=off<=len(source)-n,"fallback slice")
                body=source[off:off+n]
                require(sha(body)==f["Sha256"],"fallback source slice")
                chunks.append(body)
            result=pair("control-images/"+tag+"-source.raw","control-images/"+tag+"-C1-source.cslab2",
                        suite,chunks,report["raw_sha256"],report["candidate_sha256"],
                        [f["Key"] for f in frames],report["stored_frames"])
            require(result["raw_bytes"]==report["raw_bytes"] and
                    result["compressed_bytes"]==report["candidate_bytes"] and
                    set(result["encodings"])=={0},"raw-fallback physical identity")
            for name,order in (("random",report["random_order"]),("sequential",range(len(chunks)))):
                h=hashlib.sha256()
                for i in order:h.update(chunks[i])
                require(all(h.hexdigest()==report["expected"][lane][name]["OutputSha256"] for lane in ("C0","C1")),
                        "independent fallback restoration")
            results.append(dict(kind="fallback",suite=suite,**result))
    require(len(results)==6 and set(encoded)==set(SUITES),"retained binary coverage")
    return dict(retained_images=12,pairs=results,selftest_encoded_sha256=encoded,
                real_payload_redecoded=False,independent_blake3=False,
                decoder="python-3.14-compression.zstd")
