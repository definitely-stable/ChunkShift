# CORE011-CSM-004 · E3 reader archive

Historical evidence for #154 and #152. The parent of this archive commit is
the exact tip of #361. This archive branch is kept separately from main.
It retains the original research code, eight historical workflow definitions,
protocols, compact rows and the six E3 reports. Do not re-enable or merge
those workflows into today's CI. No release, product adoption or tuning
decision follows from this archive.

[Lineage](heads.tsv) lists each PR, its exact head, the merge base used
for analysis and the then-current head branch name. Use the SHA for replay.
[Artifact inventory](e3-archives.json) records the six Actions runs, archive
paths, original report paths, expiry at GitHub Actions, lengths and SHA-256.
ZIPs are verbatim copies of the original GitHub artifacts. Their Actions
download links can expire independently of this branch.

From a full checkout of the archive branch run

    python3 -B docs/research/results/data/CORE011-CSM-004-E3-20261015/verify.py

The checker tests ancestry, the original no-decision controls, sizes,
ZIP and compact-report SHA-256 bindings, member CRC, JSON syntax, 44
fixture CSM hashes and the 64 baseline rounds including actual active
readers and rounding of the compact series. It reads no external services.
Compare published numbers only under the original protocol. Retained
memory and observed peaks are host-specific. See the observer control
in 004 before interpreting 003. Cases in 006 include generated variants
alongside released inputs. Use a new protocol to test current sources.

Acquired 2027-01-01. The historical dates on the experiments are unchanged.
