"""Cross-check every recorded lane against the same G1 and independent oracle."""
import json
from pathlib import Path
import sys

from measure import MAPS, require


def check(prep, passes, model):
    require(len(prep) == 6 and len(passes) == 17)
    pin = "start"
    for i, stage in enumerate(prep):
        require(stage["prior"] == pin and stage["next"] == (["prepare"] * 4 + ["publish", "append"])[i])
        require(stage["peakRss"] <= 1 << 30 and stage["prepared"] == [10, 20, 30, 40, 44, 44][i])
        pin = stage["checkpoint"]
    g1 = prep[-1]["phases"][-1]
    require(g1["sequence"] == 1 and g1["locations"] == model["locations"] == 2_097_153)
    require(g1["packs"] == 42 and g1["packBytes"] == 134_224_848)
    require(g1["detail"]["indexBytes"] == model["imageBytes"] == 130_039_926)
    require(prep[-1]["peakSortFiles"] == 5 and prep[-1]["peakSortBytes"] == 92 * 2_097_153)
    for key, record in passes.items():
        require(all(record[k] == model[k] == g1[k] for k in ("generation", "root", "catalog")))
        require(record["image"] == model["imageBytes"])
        lane = key.split("-")[-1] if key != "inject" else "default"
        require(record["map"] == MAPS[lane])
    altered = passes["inject"]["result"]
    require(altered["acceptedLocally"] == model["locations"] and altered["original"] != altered["repeated"])
    require(altered["falseCatalog"] != g1["catalog"])
    require([altered["target"]] == model["lanes"]["default"]["deferredPacks"])
    require(altered["target"] in model["lanes"]["spill"]["deferredPacks"])
    for lane, cfg in model["lanes"].items():
        result = passes["coverage-" + lane]["result"]
        require(result["Packs"] == 42 and result["Locations"] == model["locations"])
        require(result["SegmentsOpened"] == 5 and result["BytesOpened"] == model["imageBytes"])
        require(result["DecodedBytes"] == 4 * model["locations"])
        require(cfg["mapBytes"] == MAPS[lane] and result["Runs"] == cfg["runs"])
        require(result["PeakTemporaryBytes"] == result["SpillBytesWritten"] == cfg["spillBytes"])
        failure = passes["reject-" + lane]["result"]
        require(failure["falseCatalog"] == altered["falseCatalog"] and failure["rejected"])
        expected = ("Repeated deferred frame across ranges." if lane == "fit"
                    else "Missing, repeated or non-contiguous frame across ranges.")
        require(failure["reason"] == expected)
    require([model["lanes"][lane]["pending"] for lane in MAPS] == [0, 49_999, 549_982])
    order = ["fit", "default", "spill", "spill", "default", "fit", "default", "fit", "fit", "default"]
    for i, lane in enumerate(order, 1):
        run = passes[f"{i:02}-{lane}"]
        result = run["result"]
        require(run["mode"] == "admit" and result["inherited"] == 0)
        require(result["decoded"] == 4 * model["locations"] and result["peakRss"] <= 1 << 30)
        require(result["imageBytes"] == result["parsedBytes"] == model["imageBytes"])
    print("G1 pins, 10 admissions, 3 coverage counters and 3 false-coverage rejections agree.")


if __name__ == "__main__":
    path = Path(sys.argv[1])
    if path.is_file():
        record = json.loads(path.read_bytes())
        check(record["preparation"], record["passes"], record["model"])
    else:
        check([json.loads((path / "prep" / f"{i}.json").read_bytes()) for i in range(1, 7)],
              {f.stem: json.loads(f.read_bytes()) for f in (path / "passes").glob("*.json")},
              json.loads((path / "model.json").read_bytes()))
