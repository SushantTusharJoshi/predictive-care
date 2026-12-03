"""Seeded, counter-based random draws for the simulated clinic.

Every draw is a hash of (seed, stream name, day, patient key, extra counter), not the next number of a shared
generator. So a patient's draws on a day never depend on which other patients exist, on the order rows are read,
or on whether earlier days ran in the same process: running the same day again gives the same numbers.
The hash is splitmix64 (applied twice), vectorised over numpy uint64 arrays.
"""
from __future__ import annotations

import hashlib
import uuid
from datetime import date

import numpy as np

_MASK = (1 << 64) - 1
_GOLDEN = np.uint64(0x9E3779B97F4A7C15)
_M1, _M2 = np.uint64(0xBF58476D1CE4E5B9), np.uint64(0x94D049BB133111EB)


def _splitmix(z: np.ndarray) -> np.ndarray:
    z = z + _GOLDEN
    z = (z ^ (z >> np.uint64(30))) * _M1
    z = (z ^ (z >> np.uint64(27))) * _M2
    return z ^ (z >> np.uint64(31))


def _scalar_key(seed: int, stream: str, day: date | None, extra: int) -> np.uint64:
    h = hashlib.blake2b(f"{seed}|{stream}|{day.toordinal() if day else 0}|{extra}".encode(), digest_size=8)
    return np.uint64(int.from_bytes(h.digest(), "little") & _MASK)


def patient_keys(patient_ids) -> np.ndarray:
    """A stable 64-bit key per patient id (the two halves of the UUID xor-ed)."""
    out = np.empty(len(patient_ids), dtype=np.uint64)
    for i, pid in enumerate(patient_ids):
        v = uuid.UUID(str(pid)).int
        out[i] = np.uint64(((v >> 64) ^ v) & _MASK)
    return out


def mix(keys: np.ndarray, values) -> np.ndarray:
    """Keys combined with a per-key integer (for a draw tied to a key and its own date, such as a last refill)."""
    with np.errstate(over="ignore"):
        return _splitmix(np.asarray(keys, dtype=np.uint64) ^ _splitmix(np.asarray(values, dtype=np.int64)
                                                                        .astype(np.uint64)))


def bits(seed: int, stream: str, day: date | None, keys: np.ndarray, extra: int = 0) -> np.ndarray:
    with np.errstate(over="ignore"):
        return _splitmix(_splitmix(np.asarray(keys, dtype=np.uint64) ^ _scalar_key(seed, stream, day, extra)))


def uniform(seed: int, stream: str, day: date | None, keys: np.ndarray, extra: int = 0) -> np.ndarray:
    """Uniform in [0, 1), one per key."""
    return (bits(seed, stream, day, keys, extra) >> np.uint64(11)).astype(np.float64) * (1.0 / (1 << 53))


def normal(seed: int, stream: str, day: date | None, keys: np.ndarray, extra: int = 0) -> np.ndarray:
    """Standard normal per key (Box-Muller on two uniforms)."""
    u1 = np.clip(uniform(seed, stream + ":a", day, keys, extra), 1e-12, 1.0)
    u2 = uniform(seed, stream + ":b", day, keys, extra)
    return np.sqrt(-2.0 * np.log(u1)) * np.cos(2.0 * np.pi * u2)


def integers(seed: int, stream: str, day: date | None, keys: np.ndarray, low: int, high: int,
             extra: int = 0) -> np.ndarray:
    """Integers in [low, high], both ends included (like random.randint)."""
    return low + np.floor(uniform(seed, stream, day, keys, extra) * (high - low + 1)).astype(np.int64)


# FROZEN: app.sim.provenance recognises simulated rows of seeded-ids days by recomputing their ids, so row_ids, bits,
# _scalar_key, _splitmix, patient_keys, clinic._name_key and ID_STREAM must stay byte-for-byte the same.
# tests/test_clinic_sim.py pins their outputs. A change needs a new ID_SCHEME and provenance code for it.
ID_SCHEME = 1
ID_STREAM = {"adherence_events": "adherence", "encounters": "encounter", "vitals": "vital",
             "pharmacy_refills": "refill"}


def row_ids(seed: int, stream: str, day: date, keys: np.ndarray, extra: int = 0) -> list[uuid.UUID]:
    """Deterministic row ids (UUID version 8, the RFC 9562 version for custom ids), one per key."""
    hi = bits(seed, stream + ":id-hi", day, keys, extra)
    lo = bits(seed, stream + ":id-lo", day, keys, extra)
    out = []
    for h, low in zip(hi.tolist(), lo.tolist(), strict=True):
        v = (int(h) << 64) | int(low)
        v = (v & ~(0xF << 76)) | (0x8 << 76)        # version 8
        v = (v & ~(0x3 << 62)) | (0x2 << 62)        # RFC 9562 variant
        out.append(uuid.UUID(int=v))
    return out
