"""Fake Khronos glTF Validator for tests (standard library only): FAKE_GLTF_MODE = ok | warnings | errors | garbage |
sleep, FAKE_GLTF_LOG = file that gets one JSON line with sys.argv[1:] per call."""
import json
import os
import sys
import time

WARN = {"code": "UNUSED_OBJECT", "message": "This object is not used.", "severity": 1, "pointer": "/textures/0"}
ERR = [
    {"code": "ACCESSOR_MIN_MISMATCH", "message": "Declared minimum value does not match.", "severity": 0,
     "pointer": "/accessors/3/min"},
    {"code": "ACCESSOR_MAX_MISMATCH", "message": "Declared maximum value does not match.", "severity": 0,
     "pointer": "/accessors/3/max"},
]


def report(messages):
    return json.dumps({"validatorVersion": "2.0.0-dev.3.10-fake", "issues": {
        "numErrors": sum(m["severity"] == 0 for m in messages), "numWarnings": sum(m["severity"] == 1 for m in messages),
        "numInfos": 0, "numHints": 0, "messages": messages, "truncated": False}})


def main():
    log = os.environ.get("FAKE_GLTF_LOG")
    if log:
        with open(log, "a", encoding="utf-8") as f:
            f.write(json.dumps(sys.argv[1:]) + "\n")
    mode = os.environ.get("FAKE_GLTF_MODE", "ok")
    if mode == "garbage":
        sys.stderr.write("Segmentation fault\n")
        return 3
    if mode == "sleep":
        time.sleep(3)
        mode = "ok"
    if mode == "warnings":
        print(report([WARN]))
    elif mode == "errors":
        print(report(ERR + [WARN]))
        return 1
    else:
        print(report([]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
