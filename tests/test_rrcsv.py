"""Scanner lists saved from an imported CSV file are checked again on the server: frequencies the radio can tune,
names without control or direction-override characters, sensible filter widths, no repeats, a channel cap, and a
clear refusal (not a crash) for anything unreadable."""
import json, os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["NO_NET"] = "1"
import banks

ok = True


def chk(name, cond, extra=""):
    global ok
    print("ok  " if cond else "FAIL", name, extra)
    ok = ok and bool(cond)


def refused(bank):
    try:
        bs.put(bank)
        return False
    except ValueError:
        return True


d = tempfile.mkdtemp()
bs = banks.BankStore(os.path.join(d, "banks.json"))

# a normal import
b = bs.put({"id": "my_imp", "name": "  County\tfire\n ems  ", "channels": [
    {"f": 154430000, "label": "FD DISPATCH", "mode": "nfm", "bw": 16000},
    {"f": 121500000.4, "label": "AIR GUARD", "mode": "am", "bw": 12000},
    {"f": 154430000, "label": "DUP", "mode": "nfm"},
    {"f": "162550000", "label": "WX1\u202e\u0000evil", "mode": "p25", "bw": 1e12},
]})
chk("name cleaned of tabs and line breaks", b["name"] == "County fire ems", b["name"])
chk("repeated frequency kept once (first wins)", [c["f"] for c in b["channels"]] == [154430000, 121500000, 162550000], b["channels"])
chk("frequency rounded to whole Hz", b["channels"][1]["f"] == 121500000)
chk("direction-override and NUL characters removed", b["channels"][2]["label"] == "WX1 evil", repr(b["channels"][2]["label"]))
chk("unknown mode becomes nfm", b["channels"][2]["mode"] == "nfm")
chk("silly filter width clamped", b["channels"][2]["bw"] == banks.BW_MAX, b["channels"][2]["bw"])
chk("long label capped at 40", len(bs.put({"id": "l", "channels": [{"f": 1.5e8, "label": "x" * 500}]})["channels"][0]["label"]) == 40)
chk("saved to disk", any(x["id"] == "my_imp" for x in json.load(open(os.path.join(d, "banks.json")))))

# refusals
for f in (0, -1, 5e4, 3e9, float("nan"), float("inf"), "abc", None):
    chk("frequency %r refused" % (f,), refused({"id": "bad", "channels": [{"f": f}]}))
chk("channel without a frequency refused", refused({"id": "bad", "channels": [{"label": "x"}]}))
chk("channel that is not an object refused", refused({"id": "bad", "channels": ["154.43"]}))
chk("channels that are not a list refused", refused({"id": "bad", "channels": "154.43"}))
chk("more than MAX_CHANNELS refused", refused({"id": "bad", "channels": [{"f": 1e8 + i} for i in range(banks.MAX_CHANNELS + 1)]}))
chk("nothing half-saved after a refusal", bs.get("bad") is None)
chk("built-in list can't be overwritten", refused({"id": bs.banks[0]["id"], "channels": []}))
big = bs.put({"id": "big", "channels": [{"f": 1e8 + i * 12500} for i in range(banks.MAX_CHANNELS)]})
chk("exactly MAX_CHANNELS accepted", len(big["channels"]) == banks.MAX_CHANNELS)
chk("channels plus a range past the cap refused",
    refused({"id": "big2", "channels": [{"f": 1e8 + i * 12500} for i in range(banks.MAX_CHANNELS)],
             "ranges": [{"start": 1.46e8, "stop": 1.461e8, "step": 25000}]}))
chk("odd thr/hang values become numbers", isinstance(bs.put({"id": "t", "thr": "x", "hang": float("nan")})["thr"], float))

# lists saved before these checks: they still load, can still be edited, and an old settings file still restores
old = [{"id": "my_old", "name": "Old", "builtin": False, "thr": 99, "hang": 2,
        "channels": [{"f": 3000000000, "label": "TYPO", "mode": "nfm", "bw": 12500}, {"f": 1.5e8, "label": "OK"}], "ranges": []}]
json.dump(old, open(os.path.join(d, "old.json"), "w"))
bo = banks.BankStore(os.path.join(d, "old.json"))
chk("old list with an odd channel loads", bo.get("my_old") and len(bo.get("my_old")["channels"]) == 2)
e = bo.put(dict(bo.get("my_old"), name="Old renamed", channels=bo.get("my_old")["channels"] + [{"f": 1.6e8}]))
chk("old list can still be edited (its odd channel is kept)", e["name"] == "Old renamed" and len(e["channels"]) == 3, e["channels"])
chk("a new out-of-range channel in an old list is still refused",
    refused({"id": "my_old", "channels": e["channels"] + [{"f": 5e9}]}))
r = bs.put({"id": "my_restored", "channels": [{"f": 3e9}, {"f": "abc"}, {"f": 1.5e8}]}, lenient=True)
chk("restoring an old settings file drops bad channels, keeps the list", [c["f"] for c in r["channels"]] == [150000000], r["channels"])

# imported names reach the scanner-log CSV download: a spreadsheet must not run them as formulas
os.environ["DATA_DIR"] = d
import server
for bad in ("=HYPERLINK(1)", "+1", "-2+3", "@SUM(1)", "\tx", "\rx"):
    chk("%r written as text in CSV downloads" % bad, server.csv_text(bad) == "'" + bad)
chk("ordinary names unchanged", server.csv_text("FD DISPATCH") == "FD DISPATCH" and server.csv_text(None) == "")

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
