"""Reading the .dat files that testDAQ writes, also while testDAQ is still writing them.

Every record is one waveform of one channel (event packer v1, see raw2root_new.cpp), little-endian:
    uint32 header    bits 31-24: protocol 0xb1 or 0xb2; bits 23-0: record size in bytes, header included
    uint32 id        10000 + 10*brdID + channel
    uint64 ttt       trigger time tag, 2 ns ticks
    uint64 tbusy     busy counter of the channel (rises when its readout was busy)
    uint16 samples   (record size - 24) / 2 ADC samples
"""

from __future__ import annotations

import mmap
import os
import struct
from array import array
from dataclasses import dataclass

import numpy as np

HEADER = struct.Struct("<IIQQ")
HEADER_SIZE = HEADER.size          # 24 bytes
PROTOCOLS = (0xB1, 0xB2)


class StreamError(ValueError):
    """The bytes are not a valid record (the file is damaged, or not a testDAQ .dat file). records: the complete
    records that parse_records read before them, which are good and counted (A2: they were lost with the error)."""

    def __init__(self, message: str = "", records: list | None = None):
        super().__init__(message)
        self.records = records if records is not None else []


@dataclass(slots=True)
class Record:
    chid: int
    ttt: int
    tbusy: int
    nsamps: int
    protocol: int
    offset: int                         # byte position of the record in its file
    samples: np.ndarray | None = None   # None when only the header was read

    @property
    def brdID(self) -> int:
        return (self.chid - 10000) // 10

    @property
    def channel(self) -> int:
        return (self.chid - 10000) % 10


def parse_records(buf, base_offset: int = 0, with_samples: bool | str = True) -> tuple[list[Record], int]:
    """The complete records at the start of buf, and the number of bytes they use. with_samples: every record's
    samples (True), none (False), or "newest": only those of each channel's newest record (and of its newest one
    with samples, if that is older), as the live view shows no other; every header is read in all three.

    Bytes after the last complete record (a record still being written) are not used. A record header that is not
    one raises StreamError, with the records before it (A2)."""
    view = memoryview(buf)
    records, pos, end = [], 0, len(view)
    newest = with_samples == "newest"
    with_samples = bool(with_samples) and not newest
    damage = ""
    while end - pos >= HEADER_SIZE:
        header, chid, ttt, tbusy = HEADER.unpack_from(view, pos)
        protocol, size = header >> 24, header & 0xFFFFFF
        if protocol not in PROTOCOLS or size < HEADER_SIZE or (size - HEADER_SIZE) % 2:
            damage = f"bad record header 0x{header:08x} at byte {base_offset + pos}"
            break
        if end - pos < size:
            break
        nsamps = (size - HEADER_SIZE) // 2
        samples = None
        if with_samples:
            samples = np.frombuffer(view, dtype="<u2", count=nsamps, offset=pos + HEADER_SIZE).copy()
        records.append(Record(chid, ttt, tbusy, nsamps, protocol, base_offset + pos, samples))
        pos += size
    if newest:
        keep = {}                       # chid: its newest record; -chid: its newest record with samples
        for i, rec in enumerate(records):
            keep[rec.chid] = i
            if rec.nsamps:
                keep[-rec.chid] = i
        for i in set(keep.values()):
            rec = records[i]
            rec.samples = np.frombuffer(view, dtype="<u2", count=rec.nsamps,
                                        offset=rec.offset - base_offset + HEADER_SIZE).copy()
    if damage:
        raise StreamError(damage, records)
    return records, pos


MAX_RECORD_BYTES = 1 << 20      # a header that claims more is not one (the longest records: 32,594 samples, 65 kB)
TAIL_CHAIN = 8                  # valid headers in a row that mark a record start in the middle of a file
TAIL_SEARCH = 256 << 10         # a record start lies within the first bytes of any piece: the longest record is 65 kB


def _record_start(buf, chids: set[int] | None, chain: int = TAIL_CHAIN) -> int | None:
    """The first even position in buf where `chain` valid record headers follow one after the other (each of a
    channel in chids, when given), all within buf; None if there is none. buf starts at an even file offset: every
    record starts at an even offset, as every record is 24 bytes plus 2 per sample (v1.0.42)."""
    n, unpack = len(buf), HEADER.unpack_from
    for start in range(0, max(0, min(n - HEADER_SIZE + 1, TAIL_SEARCH)), 2):
        pos, ok = start, 0
        while ok < chain and n - pos >= HEADER_SIZE:
            header, chid, _, _ = unpack(buf, pos)
            size = header & 0xFFFFFF
            if ((header >> 24) not in PROTOCOLS or size < HEADER_SIZE or (size - HEADER_SIZE) % 2
                    or size > MAX_RECORD_BYTES or (chids is not None and chid not in chids)):
                break
            pos += size
            ok += 1
        if ok == chain:
            return start
    return None


def newest_in_tail(path: str, nbytes: int, chids: set[int] | None = None) -> tuple[dict[int, Record], int]:
    """The newest record of each channel in the last nbytes of a .dat file that testDAQ may still be writing, with
    its samples, and the file's size (v1.0.42: the live plot shows the newest triggers even when the counters' reader
    is behind). The bytes are read once, from where testDAQ has just written them (the page cache, not the disk); a
    record start is found in them (TAIL_CHAIN valid headers in a row, of the run's channels), and the headers are
    followed to the last complete record. Only the newest record of each channel is made. ({}, size) when the bytes
    hold no record start (a file just begun: the counters' reader shows it)."""
    with open(path, "rb") as fh:
        size = os.fstat(fh.fileno()).st_size
        off = max(0, size - nbytes)
        off -= off % 2
        buf = os.pread(fh.fileno(), size - off, off)
    start = 0 if off == 0 else _record_start(buf, chids)
    if start is None:
        return {}, size
    last, pos, n, unpack = {}, start, len(buf), HEADER.unpack_from
    while n - pos >= HEADER_SIZE:
        header, chid, ttt, tbusy = unpack(buf, pos)
        size_rec = header & 0xFFFFFF
        if (header >> 24) not in PROTOCOLS or size_rec < HEADER_SIZE or (size_rec - HEADER_SIZE) % 2:
            break                       # not a record: the rest is not trusted (the counters' reader says why)
        if n - pos < size_rec:
            break                       # the record testDAQ is writing now
        last[chid] = (pos, ttt, tbusy, size_rec, header >> 24)
        pos += size_rec
    out = {}
    for chid, (p, ttt, tbusy, size_rec, protocol) in last.items():
        nsamps = (size_rec - HEADER_SIZE) // 2
        samples = np.frombuffer(buf, dtype="<u2", count=nsamps, offset=p + HEADER_SIZE).copy()
        out[chid] = Record(chid, ttt, tbusy, nsamps, protocol, off + p, samples)
    return out, size


class RawFollower:
    """Follows a growing .dat file: every poll() returns the records completed since the last poll.

    A read that fails (an NFS error) closes the file and the next poll goes on from where it was; a record header
    that is not one (the file is damaged) ends the following for good: `damaged` says where, and the StreamError
    raised carries the records of that read before it (A2: they were lost with it). (Before, both started the file
    again from byte 0 with the old bytes still waiting: every record was counted twice, or the waiting bytes grew by a
    whole read at every poll.)"""

    def __init__(self, path: str, max_bytes_per_poll: int = 64 << 20, with_samples: bool | str = True):
        self.path = path
        self.max_bytes = max_bytes_per_poll
        self.with_samples = with_samples
        self._file = None
        self._pending = bytearray()
        self._pending_offset = 0        # file offset of the first pending byte
        self.bytes_read = 0             # file offset of the next byte to read
        self.damaged = ""
        self.finished = False           # testDAQ writes a newer file: this one is read to its end and closed
        self.size = None                # the file's size when it was last polled (for the page)

    def poll(self) -> list[Record]:
        if self.damaged or self.finished:
            return []
        if self._file is None:
            if not os.path.exists(self.path):
                return []               # testDAQ has not created it yet
            self._file = open(self.path, "rb")
            self._file.seek(self.bytes_read)
        chunk = self._file.read(self.max_bytes)
        if not chunk:
            return []
        self.bytes_read += len(chunk)
        self._pending += chunk
        try:
            records, used = parse_records(self._pending, self._pending_offset, self.with_samples)
        except StreamError as err:
            self.damaged = str(err)
            self._pending = bytearray()     # a new one: the error still holds a view of the old one
            self.close()
            raise
        del self._pending[:used]
        self._pending_offset += used
        return records

    def more_waiting(self) -> bool:
        """True if the file holds bytes this follower has not read yet."""
        return self._file is not None and os.path.getsize(self.path) > self.bytes_read

    def close(self) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None


class Headers:
    """The headers of a data file's waveforms as arrays, in file order: chid, ttt, tbusy, nsamps, offset (a .dat
    file: the record's byte position; a ROOT file: its entry in the channel's tree) and protocol, 32 bytes a
    waveform (a Record object each took 280 bytes and more: a 2 GB file of short records needed several GB).
    Records are made when asked for: headers[i], iteration. damaged: why a .dat file was read only up to a point
    (a record header that is not one), else ""."""

    def __init__(self, chid, ttt, tbusy, nsamps, offset, protocol=None, damaged: str = ""):
        self.chid = np.asarray(chid, dtype=np.int64)
        self.ttt = np.asarray(ttt, dtype=np.uint64)
        self.tbusy = np.asarray(tbusy, dtype=np.uint64)
        self.nsamps = np.asarray(nsamps, dtype=np.int64)
        self.offset = np.asarray(offset, dtype=np.int64)
        self.protocol = (np.full(len(self.chid), 0xB1, dtype=np.uint8) if protocol is None
                         else np.asarray(protocol, dtype=np.uint8))
        self.damaged = damaged

    def __len__(self) -> int:
        return len(self.chid)

    def __bool__(self) -> bool:
        return len(self.chid) > 0

    def __getitem__(self, i):
        if isinstance(i, slice):
            return [self[k] for k in range(*i.indices(len(self)))]
        i = int(i)
        return Record(int(self.chid[i]), int(self.ttt[i]), int(self.tbusy[i]), int(self.nsamps[i]),
                      int(self.protocol[i]), int(self.offset[i]))

    def __iter__(self):
        for row in zip(self.chid.tolist(), self.ttt.tolist(), self.tbusy.tolist(), self.nsamps.tolist(),
                       self.protocol.tolist(), self.offset.tolist()):
            yield Record(*row)

    @property
    def board(self) -> np.ndarray:
        return (self.chid - 10000) // 10


def index_headers(path: str, tolerant: bool = True) -> Headers:
    """The headers of every complete record of a .dat file (no samples), as arrays. A record header that is not
    one (a damaged file) ends the reading: tolerant, the records before it are given with `damaged` saying where
    (raw2root_new converts them too); else StreamError."""
    chid, ttt, tbusy, nsamps, offset, protocol = (array("q"), array("Q"), array("Q"), array("q"), array("q"),
                                                  array("B"))
    damaged = ""
    with open(path, "rb") as f:
        size = os.fstat(f.fileno()).st_size
        if size:
            with mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
                pos, unpack = 0, HEADER.unpack_from
                while pos + HEADER_SIZE <= size:
                    header, c, t, b = unpack(mm, pos)
                    proto, length = header >> 24, header & 0xFFFFFF
                    if proto not in PROTOCOLS or length < HEADER_SIZE or (length - HEADER_SIZE) % 2:
                        damaged = f"bad record header 0x{header:08x} at byte {pos} of {path}"
                        if not tolerant:
                            raise StreamError(damaged)
                        break
                    if pos + length > size:
                        break           # the last record is not complete (the file is still being written)
                    chid.append(c)
                    ttt.append(t)
                    tbusy.append(b)
                    nsamps.append((length - HEADER_SIZE) // 2)
                    offset.append(pos)
                    protocol.append(proto)
                    pos += length
    return Headers(np.frombuffer(chid, np.int64), np.frombuffer(ttt, np.uint64), np.frombuffer(tbusy, np.uint64),
                   np.frombuffer(nsamps, np.int64), np.frombuffer(offset, np.int64), np.frombuffer(protocol, np.uint8),
                   damaged)


def index_file(path: str) -> list[Record]:
    """Headers of every record of a finished file (no samples), as Records; StreamError on a damaged file."""
    return list(index_headers(path, tolerant=False))


def read_samples(path: str, record: Record) -> np.ndarray:
    """The samples of one record found with index_file()."""
    with open(path, "rb") as f:
        f.seek(record.offset + HEADER_SIZE)
        return np.frombuffer(f.read(2 * record.nsamps), dtype="<u2").copy()


def read_samples_many(items: list[tuple[str, Record]]) -> list[np.ndarray | None]:
    """The samples of many records, (data file, record header) each, in their order: each file is opened once and
    every record read where it lies (the live plot of the newest second, v1.0.39: up to 512 records of each channel
    shown, a second). A record whose samples were kept (record.samples) needs no file; one that cannot be read (a
    part deleted, a network error, a file cut short) gives None."""
    out: list[np.ndarray | None] = [None] * len(items)
    by_path: dict[str, list[int]] = {}
    for i, (path, rec) in enumerate(items):
        if rec.samples is not None:
            out[i] = rec.samples
        elif path:
            by_path.setdefault(path, []).append(i)
    for path, where in by_path.items():
        try:
            fd = os.open(path, os.O_RDONLY)
        except OSError:
            continue
        try:
            for i in where:
                rec = items[i][1]
                try:
                    raw = os.pread(fd, 2 * rec.nsamps, rec.offset + HEADER_SIZE)
                except OSError:
                    continue
                if len(raw) == 2 * rec.nsamps:
                    out[i] = np.frombuffer(raw, dtype="<u2")
        finally:
            os.close(fd)
    return out
