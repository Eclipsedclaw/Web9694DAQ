"""Reading the ROOT files that raw2root_new makes from testDAQ's .dat files, with uproot (no ROOT needed).

A file has one TTree per channel, ch<id> with id = 10000 + 10*brdID + channel, and one entry per waveform
in the order of the .dat file: ttt, tbusy, nsamps, chdata[nsamps] (the ADC samples), and what raw2root_new
derives from them (baseline, rms, area, ...); see ad9694daqtrigchain/src/raw2root_new.cpp.

Check that a ROOT file holds the same waveforms as its .dat file (exit code 0: yes, 1: no, 2: the ROOT file
cannot be read, 3: the .dat file is damaged after some point and the ROOT file holds the same waveforms up to
there, 4: the files could not be read now):
    python -m xiaolab_daq_gui.core.rootfile RUN.dat RUN.root
"""

from __future__ import annotations

import argparse
import re
from collections import Counter

import numpy as np

from xiaolab_daq_gui.core.rawstream import Headers, Record, StreamError, index_headers, read_samples

TREE_NAME = re.compile(r"^ch(\d{5})$")
BRANCHES = ("ttt", "tbusy", "nsamps", "chdata")


class RootFormatError(ValueError):
    """Not a ROOT file of raw2root_new, or a damaged one."""


class RootFile:
    """An open ROOT file of raw2root_new: the headers of all its waveforms, and the samples of any of them.

    Its Records have offset = the entry number in the channel's tree (in a .dat file: the byte position)."""

    def __init__(self, path: str):
        import uproot       # here, not at the top: it takes a while to load, and only ROOT files need it
        self.path = path
        try:
            self._file = uproot.open(path)
            names = self._file.keys(recursive=False, cycle=False, filter_classname="TTree")
        except Exception as err:        # uproot reports a bad file with many kinds of exception
            raise RootFormatError(f"{path} is not a ROOT file that can be read ({err})") from err
        self.trees = {}
        try:
            for name in names:
                m = TREE_NAME.match(name)
                if m:
                    tree = self._file[name]
                    missing = [b for b in BRANCHES if b not in tree.keys()]
                    if missing:
                        raise RootFormatError(f"{path}: tree {name} lacks {', '.join(missing)}")
                    self.trees[int(m[1])] = tree
        except RootFormatError:
            self._file.close()
            raise
        except Exception as err:        # a damaged tree: said so, and the file is closed (C20)
            self._file.close()
            raise RootFormatError(f"{path}: a tree cannot be read ({err})") from err
        if not self.trees:
            self._file.close()
            raise RootFormatError(f"{path} has no trees ch<id>: not a file of raw2root_new")

    def records(self) -> Headers:
        """The header of every waveform, in time order (ttt), as arrays (offset: the entry in the channel's tree).
        Within a trigger the channels come in order, as in the .dat file, so the live counters (LiveStats) count
        them the same way."""
        parts = []
        for chid, tree in sorted(self.trees.items()):
            try:
                a = tree.arrays(["ttt", "tbusy", "nsamps"], library="np")
            except Exception as err:        # a damaged file
                raise RootFormatError(f"{self.path}: cannot read tree ch{chid} ({err})") from err
            n = len(a["ttt"])
            parts.append((np.full(n, chid, np.int64), a["ttt"].astype(np.uint64), a["tbusy"].astype(np.uint64),
                          a["nsamps"].astype(np.int64), np.arange(n, dtype=np.int64)))
        if not parts:
            return Headers([], [], [], [], [], protocol=[])
        chid, ttt, tbusy, nsamps, entry = (np.concatenate(x) for x in zip(*parts))
        order = np.argsort(ttt, kind="stable")      # stable: a channel's own order and the channel order stay
        return Headers(chid[order], ttt[order], tbusy[order], nsamps[order], entry[order], protocol=None)

    def samples(self, record: Record) -> np.ndarray:
        """The samples of one waveform of records()."""
        tree = self.trees[record.chid]
        try:
            data = tree["chdata"].array(entry_start=record.offset, entry_stop=record.offset + 1, library="np")
        except Exception as err:
            raise RootFormatError(f"{self.path}: cannot read waveform {record.offset} of ch{record.chid} "
                                  f"({err})") from err
        return np.asarray(data[0], dtype=np.uint16)

    def waveforms_per_channel(self) -> dict[int, int]:
        return {chid: int(tree.num_entries) for chid, tree in self.trees.items()}

    def close(self) -> None:
        self._file.close()


def open_data_file(path: str):
    """(records, samples(record), close()) of a ROOT file of raw2root_new (.root) or a .dat file of testDAQ."""
    if path.lower().endswith(".root"):
        f = RootFile(path)
        try:
            return f.records(), f.samples, f.close
        except RootFormatError:
            f.close()
            raise
    return index_headers(path), (lambda record: read_samples(path, record)), (lambda: None)


def compare(dat: str, root: str) -> tuple[int, int, list[str], str]:
    """(waveforms in the .dat file, in the ROOT file, channels whose counts differ, where the .dat file is
    damaged ("" when it is not): raw2root_new converts what comes before the damage, and so is it compared)."""
    headers = index_headers(dat)
    chids, counts = np.unique(headers.chid, return_counts=True)
    in_dat = Counter({int(c): int(n) for c, n in zip(chids, counts)})
    f = RootFile(root)
    try:
        in_root = f.waveforms_per_channel()
    finally:
        f.close()
    differ = [f"ch{c}: {in_dat.get(c, 0)} in the .dat, {in_root.get(c, 0)} in the ROOT file"
              for c in sorted(set(in_dat) | set(in_root)) if in_dat.get(c, 0) != in_root.get(c, 0)]
    return sum(in_dat.values()), sum(in_root.values()), differ, headers.damaged


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Does a ROOT file of raw2root_new hold the same waveforms, per "
                                             "channel, as its .dat file?")
    ap.add_argument("dat")
    ap.add_argument("root")
    args = ap.parse_args(argv)
    try:
        n_dat, n_root, differ, damaged = compare(args.dat, args.root)
    except RootFormatError as err:
        print(f"check failed: {err}")
        return 2
    except (OSError, StreamError) as err:       # the files could not be read now (C6: not a reason to delete one)
        print(f"check could not read the files: {err}")
        return 4
    print(f"check: {n_dat} waveforms in the .dat file, {n_root} in the ROOT file"
          + (f" (the .dat file is damaged: {damaged}; the waveforms before it are compared)" if damaged else ""))
    for line in differ[:10]:
        print("  " + line)
    if len(differ) > 10:
        print(f"  ... and {len(differ) - 10} more channels")
    return 1 if differ else 3 if damaged else 0


if __name__ == "__main__":
    raise SystemExit(main())
