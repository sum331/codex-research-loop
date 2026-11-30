"""Replay the recorded method and print the exact held-out measurements."""
import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "scripts"))
import method_discovery as md


def main():
    record = json.loads((HERE / "record.json").read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory(prefix="rl-slope-") as directory:
        project = Path(directory).resolve()
        study = md.study_path(project, "slope")
        state = md.start(project, study, record["question"], record["goal"], 1, HERE / "protocol.json")
        if state["protocol"]["id"] != record["protocol_id"]:
            raise ValueError("This evaluator differs from the recorded protocol")
        implementation = {"correspondence": record["correspondence"],
                          "files": {"candidate.py": (HERE / "candidate.py").read_text(encoding="utf-8")}}
        for response in (record["frame"], record["theory"], record["review"], implementation):
            state = md.submit(project, study, response, state["revision"])
        while state["phase"] in md.EXPERIMENT:
            state = md.evaluate(project, study, state["revision"])
        print(json.dumps({"phase": state["phase"], "protocol": state["protocol"]["id"],
                          "evidence": [{k: v for k, v in e.items() if k != "artifacts"}
                                       for e in state["trials"][0]["evidence"]]}, ensure_ascii=True, indent=2))
        return 0 if state["phase"] == "validated_for_protocol" else 1


if __name__ == "__main__":
    raise SystemExit(main())
