"""ft8.py - FT8, the weak-signal digital mode radio amateurs use for short contacts, in pure Python and numpy.

  pack / unpack      77-bit messages: CQ, call call grid, reports (+/-dd, R+/-dd, RRR, RR73, 73), non-standard
                     calls (type 4, hashed partner) and free text (type 0.0); telemetry (0.5) is shown as hex
  encode             CRC-14, LDPC(174,91), Gray map and Costas sync: 79 tones
  synth              8-GFSK audio (or complex baseband) for those tones
  Decoder            waterfall over one 15 s slot, Costas sync search with half-symbol time and half-tone frequency
                     steps, soft bit likelihoods, belief-propagation LDPC (all candidates at once), CRC check,
                     unpack, de-duplication and an SNR estimate in the usual 2500 Hz reference bandwidth
  CallHashes         callsigns seen recently, so 10/12/22-bit hashed callsigns can be shown by name
  Ft8Tap             the live decoder: 48 kHz channel in, cut to 4 kHz, gathered into UTC 15 s slots, each slot
                     decoded on a worker thread so the radio loop never waits

Every FT8 transmission starts 0.5 s after a UTC quarter-minute and lasts 12.64 s: 79 symbols of 0.16 s, each one
of 8 tones 6.25 Hz apart. Three 7-symbol Costas patterns (start, middle, end) let the decoder find each signal in
time and frequency; the other 58 symbols carry 174 coded bits.
"""
import collections
import math
import queue
import threading
import time

import numpy as np
from scipy import ndimage

import dsp

SYMBOL_S = 0.16                 # symbol length, seconds
TONE_HZ = 6.25                  # tone spacing (1 / symbol length)
SLOT_S = 15.0                   # one transmit/receive period
START_S = 0.5                   # transmissions start this long after the slot boundary
NN, ND = 79, 58                 # channel symbols, data symbols
LDPC_N, LDPC_K, LDPC_M = 174, 91, 83

# Standard FT8 dial frequencies (USB): the signals sit 200-3000 Hz above these.
BANDS = (
    ("160m", 1.840e6), ("80m", 3.573e6), ("60m", 5.357e6), ("40m", 7.074e6), ("30m", 10.136e6), ("20m", 14.074e6),
    ("17m", 18.100e6), ("15m", 21.074e6), ("12m", 24.915e6), ("10m", 28.074e6), ("6m", 50.313e6), ("2m", 144.174e6),
)
BAND_DIAL = dict(BANDS)

# ----------------------------------------------------------------------------------------------------- tables
# The Costas array, Gray map and LDPC(174,91) generator and parity-check tables below are taken from ft8_lib:
#
#   MIT License
#
#   Copyright (c) 2018 Kārlis Goba
#
#   Permission is hereby granted, free of charge, to any person obtaining a copy
#   of this software and associated documentation files (the "Software"), to deal
#   in the Software without restriction, including without limitation the rights
#   to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
#   copies of the Software, and to permit persons to whom the Software is
#   furnished to do so, subject to the following conditions:
#
#   The above copyright notice and this permission notice shall be included in all
#   copies or substantial portions of the Software.
#
#   THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
#   IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
#   FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
#   AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
#   LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
#   OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
#   SOFTWARE.

COSTAS = (3, 1, 4, 0, 6, 5, 2)
GRAY = (0, 1, 3, 2, 5, 6, 4, 7)          # three coded bits (as a number) -> tone

# Generator: row i gives parity bit i as the XOR of the message bits set in it (91 bits, MSB first, hex).
_GEN_HEX = (
    "8329ce11bf31eaf509f27fc0",
    "761c264e25c2593354931320",
    "dc265902fb277c6410a1bdc0",
    "1b3f417858cd2dd33ec7f620",
    "09fda4fee04195fd034783a0",
    "077cccc11b8873ed5c3d48a0",
    "29b62afe3ca036f4fe1a9da0",
    "6054faf5f35d96d3b0c8c3e0",
    "e20798e4310eed27884ae900",
    "775c9c08e80e26ddae563180",
    "b0b811028c2bf997213487c0",
    "18a0c9231fc60adf5c5ea320",
    "76471e8302a0721e01b12b80",
    "ffbccb80ca8341fafb47b2e0",
    "66a72a158f9325a2bf671700",
    "c4243689fe85b1c51363a180",
    "0dff739414d1a1b34b1c2700",
    "15b48830636c8b99894972e0",
    "29a89c0d3de81d665489b0e0",
    "4f126f37fa51cbe61bd6b940",
    "99c47239d0d97d3c84e09400",
    "1919b75119765621bb4f1e80",
    "09db12d731faee0b86df6b80",
    "488fc33df43fbdeea4eafb40",
    "827423ee40b675f756eb5fe0",
    "abe197c484cb74757144a9a0",
    "2b500e4bc0ec5a6d2bdbdd00",
    "c474aa53d702187616693600",
    "8eba1a13db3390bd6718cec0",
    "753844673a27782cc42012e0",
    "06ff83a145c37035a5c12680",
    "3b37417858cc2dd33ec3f620",
    "9a4a5a28ee17ca9c324842c0",
    "bc29f465309c977e89610a40",
    "2663ae6ddf8b5ce2bb294880",
    "46f231efe457034c18144180",
    "3fb2ce85abe9b0c72e06fbe0",
    "de87481f282c153971a0a2e0",
    "fcd7ccf23c69fa99bba14120",
    "f0261447e9490ca8e474cec0",
    "4410115818196f95cdd70120",
    "088fc31df4bfbde2a4eafb40",
    "b8fef1b6307729fb0a078c00",
    "5afea7acccb77bbc9d99a900",
    "49a7016ac653f65ecdc90760",
    "1944d085be4e7da8d6cc7d00",
    "251f62adc4032f0ee7140020",
    "56471f8702a0721e00b12b80",
    "2b8e4923f2dd51e2d537fa00",
    "6b550a40a66f4755de95c260",
    "a18ad28d4e27fe92a4f6c840",
    "10c2e586388cb82a3d807580",
    "ef34a41817ee02133db2eb00",
    "7e9c0c54325a9c15836e0000",
    "3693e572d1fde4cdf079e860",
    "bfb2cec5abe1b0c72e07fbe0",
    "7ee18230c583cccc57d4b080",
    "a066cb2fedafc9f526641260",
    "bb23725abc47cc5f4cc4cd20",
    "ded9dba3bee40c59b5609b40",
    "d9a7016ac653e6decdc90360",
    "9ad46aed5f707f280ab5fc40",
    "e5921c77822587316d7d3c20",
    "4f14da8242a8b86dca733520",
    "8b8b507ad467d4441df770e0",
    "22831c9cf1169467ad04b680",
    "213b838fe2ae54c38ee71800",
    "5d926b6dd71f085181a4e120",
    "66ab79d4b29ee6e69509e560",
    "958148682d748a38dd68baa0",
    "b8ce020cf069c32a723ab140",
    "f4331d6d461607e957527460",
    "6da23ba424b9596133cf9c80",
    "a636bcbc7b30c5fbeae67fe0",
    "5cb0d86a07df654a9089a200",
    "f11f106848780fc9ecdd80a0",
    "1fbb5364fb8d2c9d730d5ba0",
    "fcb86bc70a50c9d02a5d0340",
    "a534433029eac15f322e34c0",
    "c989d9c7c3d3b8c55d751300",
    "7bb38b2f0186d46643ae9620",
    "2644ebadeb44b9467d1f42c0",
    "608cc857594bfbb55d696000",
)
# Parity checks: the codeword bits (1-based) that must XOR to zero; rows with six bits end in a 0.
_NM = (
    (4, 31, 59, 91, 92, 96, 153), (5, 32, 60, 93, 115, 146, 0), (6, 24, 61, 94, 122, 151, 0),
    (7, 33, 62, 95, 96, 143, 0), (8, 25, 63, 83, 93, 96, 148), (6, 32, 64, 97, 126, 138, 0),
    (5, 34, 65, 78, 98, 107, 154), (9, 35, 66, 99, 139, 146, 0), (10, 36, 67, 100, 107, 126, 0),
    (11, 37, 67, 87, 101, 139, 158), (12, 38, 68, 102, 105, 155, 0), (13, 39, 69, 103, 149, 162, 0),
    (8, 40, 70, 82, 104, 114, 145), (14, 41, 71, 88, 102, 123, 156), (15, 42, 59, 106, 123, 159, 0),
    (1, 33, 72, 106, 107, 157, 0), (16, 43, 73, 108, 141, 160, 0), (17, 37, 74, 81, 109, 131, 154),
    (11, 44, 75, 110, 121, 166, 0), (45, 55, 64, 111, 130, 161, 173), (8, 46, 71, 112, 119, 166, 0),
    (18, 36, 76, 89, 113, 114, 143), (19, 38, 77, 104, 116, 163, 0), (20, 47, 70, 92, 138, 165, 0),
    (2, 48, 74, 113, 128, 160, 0), (21, 45, 78, 83, 117, 121, 151), (22, 47, 58, 118, 127, 164, 0),
    (16, 39, 62, 112, 134, 158, 0), (23, 43, 79, 120, 131, 145, 0), (19, 35, 59, 73, 110, 125, 161),
    (20, 36, 63, 94, 136, 161, 0), (14, 31, 79, 98, 132, 164, 0), (3, 44, 80, 124, 127, 169, 0),
    (19, 46, 81, 117, 135, 167, 0), (7, 49, 58, 90, 100, 105, 168), (12, 50, 61, 118, 119, 144, 0),
    (13, 51, 64, 114, 118, 157, 0), (24, 52, 76, 129, 148, 149, 0), (25, 53, 69, 90, 101, 130, 156),
    (20, 46, 65, 80, 120, 140, 170), (21, 54, 77, 100, 140, 171, 0), (35, 82, 133, 142, 171, 174, 0),
    (14, 30, 83, 113, 125, 170, 0), (4, 29, 68, 120, 134, 173, 0), (1, 4, 52, 57, 86, 136, 152),
    (26, 51, 56, 91, 122, 137, 168), (52, 84, 110, 115, 145, 168, 0), (7, 50, 81, 99, 132, 173, 0),
    (23, 55, 67, 95, 172, 174, 0), (26, 41, 77, 109, 141, 148, 0), (2, 27, 41, 61, 62, 115, 133),
    (27, 40, 56, 124, 125, 126, 0), (18, 49, 55, 124, 141, 167, 0), (6, 33, 85, 108, 116, 156, 0),
    (28, 48, 70, 85, 105, 129, 158), (9, 54, 63, 131, 147, 155, 0), (22, 53, 68, 109, 121, 174, 0),
    (3, 13, 48, 78, 95, 123, 0), (31, 69, 133, 150, 155, 169, 0), (12, 43, 66, 89, 97, 135, 159),
    (5, 39, 75, 102, 136, 167, 0), (2, 54, 86, 101, 135, 164, 0), (15, 56, 87, 108, 119, 171, 0),
    (10, 44, 82, 91, 111, 144, 149), (23, 34, 71, 94, 127, 153, 0), (11, 49, 88, 92, 142, 157, 0),
    (29, 34, 87, 97, 147, 162, 0), (30, 50, 60, 86, 137, 142, 162), (10, 53, 66, 84, 112, 128, 165),
    (22, 57, 85, 93, 140, 159, 0), (28, 32, 72, 103, 132, 166, 0), (28, 29, 84, 88, 117, 143, 150),
    (1, 26, 45, 80, 128, 147, 0), (17, 27, 89, 103, 116, 153, 0), (51, 57, 98, 163, 165, 172, 0),
    (21, 37, 73, 138, 152, 169, 0), (16, 47, 76, 130, 137, 154, 0), (3, 24, 30, 72, 104, 139, 0),
    (9, 40, 90, 106, 134, 151, 0), (15, 58, 60, 74, 111, 150, 163), (18, 42, 79, 144, 146, 152, 0),
    (25, 38, 65, 99, 122, 160, 0), (17, 42, 75, 129, 170, 172, 0),
)
# For each codeword bit, the three parity checks (1-based) it takes part in.
_MN = (
    (16, 45, 73), (25, 51, 62), (33, 58, 78), (1, 44, 45), (2, 7, 61), (3, 6, 54),
    (4, 35, 48), (5, 13, 21), (8, 56, 79), (9, 64, 69), (10, 19, 66), (11, 36, 60),
    (12, 37, 58), (14, 32, 43), (15, 63, 80), (17, 28, 77), (18, 74, 83), (22, 53, 81),
    (23, 30, 34), (24, 31, 40), (26, 41, 76), (27, 57, 70), (29, 49, 65), (3, 38, 78),
    (5, 39, 82), (46, 50, 73), (51, 52, 74), (55, 71, 72), (44, 67, 72), (43, 68, 78),
    (1, 32, 59), (2, 6, 71), (4, 16, 54), (7, 65, 67), (8, 30, 42), (9, 22, 31),
    (10, 18, 76), (11, 23, 82), (12, 28, 61), (13, 52, 79), (14, 50, 51), (15, 81, 83),
    (17, 29, 60), (19, 33, 64), (20, 26, 73), (21, 34, 40), (24, 27, 77), (25, 55, 58),
    (35, 53, 66), (36, 48, 68), (37, 46, 75), (38, 45, 47), (39, 57, 69), (41, 56, 62),
    (20, 49, 53), (46, 52, 63), (45, 70, 75), (27, 35, 80), (1, 15, 30), (2, 68, 80),
    (3, 36, 51), (4, 28, 51), (5, 31, 56), (6, 20, 37), (7, 40, 82), (8, 60, 69),
    (9, 10, 49), (11, 44, 57), (12, 39, 59), (13, 24, 55), (14, 21, 65), (16, 71, 78),
    (17, 30, 76), (18, 25, 80), (19, 61, 83), (22, 38, 77), (23, 41, 50), (7, 26, 58),
    (29, 32, 81), (33, 40, 73), (18, 34, 48), (13, 42, 64), (5, 26, 43), (47, 69, 72),
    (54, 55, 70), (45, 62, 68), (10, 63, 67), (14, 66, 72), (22, 60, 74), (35, 39, 79),
    (1, 46, 64), (1, 24, 66), (2, 5, 70), (3, 31, 65), (4, 49, 58), (1, 4, 5),
    (6, 60, 67), (7, 32, 75), (8, 48, 82), (9, 35, 41), (10, 39, 62), (11, 14, 61),
    (12, 71, 74), (13, 23, 78), (11, 35, 55), (15, 16, 79), (7, 9, 16), (17, 54, 63),
    (18, 50, 57), (19, 30, 47), (20, 64, 80), (21, 28, 69), (22, 25, 43), (13, 22, 37),
    (2, 47, 51), (23, 54, 74), (26, 34, 72), (27, 36, 37), (21, 36, 63), (29, 40, 44),
    (19, 26, 57), (3, 46, 82), (14, 15, 58), (33, 52, 53), (30, 43, 52), (6, 9, 52),
    (27, 33, 65), (25, 69, 73), (38, 55, 83), (20, 39, 77), (18, 29, 56), (32, 48, 71),
    (42, 51, 59), (28, 44, 79), (34, 60, 62), (31, 45, 61), (46, 68, 77), (6, 24, 76),
    (8, 10, 78), (40, 41, 70), (17, 50, 53), (42, 66, 68), (4, 22, 72), (36, 64, 81),
    (13, 29, 47), (2, 8, 81), (56, 67, 73), (5, 38, 50), (12, 38, 64), (59, 72, 80),
    (3, 26, 79), (45, 76, 81), (1, 65, 74), (7, 18, 77), (11, 56, 59), (14, 39, 54),
    (16, 37, 66), (10, 28, 55), (15, 60, 70), (17, 25, 82), (20, 30, 31), (12, 67, 68),
    (23, 75, 80), (27, 32, 62), (24, 69, 75), (19, 21, 71), (34, 53, 61), (35, 46, 47),
    (33, 59, 76), (40, 43, 83), (41, 42, 63), (49, 75, 83), (20, 44, 48), (42, 49, 57),
)
# Bits in each parity check.
_NUM_ROWS = (7, 6, 6, 6, 7, 6, 7, 6, 6, 7, 6, 6, 7, 7, 6, 6, 6, 7, 6, 7, 6, 7, 6, 6, 6, 7, 6, 6, 6, 7, 6, 6, 6, 6, 7, 6, 6, 6, 7, 7, 6, 6, 6, 6, 7, 7, 6, 6, 6, 6, 7, 6, 6, 6, 7, 6, 6, 6, 6, 7, 6, 6, 6, 7, 6, 6, 6, 7, 7, 6, 6, 7, 6, 6, 6, 6, 6, 6, 6, 7, 6, 6, 6)

# ----------------------------------------------------------------------------------------------------- derived tables
_GEN = np.array([[(int(h, 16) >> (95 - j)) & 1 for j in range(LDPC_K)] for h in _GEN_HEX], dtype=np.uint8)   # (83, 91)


def _edges():
    """Edges of the Tanner graph numbered check by check, plus the lookups the batched decoder needs."""
    n_edges = sum(_NUM_ROWS)
    chk = np.full((LDPC_M, 7), n_edges, dtype=np.int64)          # edge ids per check; n_edges marks an empty slot
    chk_var = np.full((LDPC_M, 7), LDPC_N, dtype=np.int64)       # variable per check slot; LDPC_N is a dummy (always 0)
    edge_var = np.zeros(n_edges, dtype=np.int64)
    var_edges = [[] for _ in range(LDPC_N)]
    e = 0
    for m in range(LDPC_M):
        for i in range(_NUM_ROWS[m]):
            v = _NM[m][i] - 1
            chk[m, i], chk_var[m, i], edge_var[e] = e, v, v
            var_edges[v].append(e)
            e += 1
    return chk, chk_var, edge_var, np.array(var_edges, dtype=np.int64), chk.ravel() < n_edges


_CHK, _CHK_VAR, _EDGE_VAR, _VAR_EDGES, _CHK_VALID = _edges()
_N_EDGES = len(_EDGE_VAR)

# ----------------------------------------------------------------------------------------------------- bits and CRC


def int_to_bits(v, n):
    return np.array([(v >> (n - 1 - i)) & 1 for i in range(n)], dtype=np.uint8)


def bits_to_int(bits):
    v = 0
    for b in bits:
        v = (v << 1) | int(b)
    return v


def crc14(bits):
    """CRC-14 (polynomial 0x2757, MSB first, zero start) over a sequence of bits."""
    rem = 0
    for b in bits:
        rem ^= (int(b) & 1) << 13
        rem = ((rem << 1) ^ 0x2757) if rem & 0x2000 else (rem << 1)
        rem &= 0x3FFF
    return rem


def crc77(p77):
    """The FT8 CRC of a 77-bit payload: computed over the payload zero-extended to 82 bits."""
    return crc14(int_to_bits(p77 << 5, 82))


def ldpc_encode(m91):
    """91 message bits (payload + CRC) -> 174-bit codeword (the message followed by 83 parity bits)."""
    m91 = np.asarray(m91, dtype=np.uint8)
    return np.concatenate((m91, (_GEN.astype(np.int64) @ m91) & 1)).astype(np.uint8)


def encode(p77):
    """77-bit payload -> 79 channel tones (0-7)."""
    a91 = (p77 << 14) | crc77(p77)
    cw = ldpc_encode(int_to_bits(a91, LDPC_K))
    data = [GRAY[cw[3 * i] * 4 + cw[3 * i + 1] * 2 + cw[3 * i + 2]] for i in range(ND)]
    return np.array(list(COSTAS) + data[:29] + list(COSTAS) + data[29:] + list(COSTAS), dtype=np.int64)


# ----------------------------------------------------------------------------------------------------- message packing
NTOKENS = 2063592
MAX22 = 4194304
MAXGRID4 = 32400
_FULL = " 0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ+-./?"     # free text
_A38 = " 0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ/"           # 58-bit calls and hashes
_A37 = " 0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_A36 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_NUM = "0123456789"
_LET = " ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def hash22(call):
    """The 22-bit callsign hash (10 and 12-bit hashes are its top bits)."""
    n = 0
    s = call.strip().upper()[:11].ljust(11)
    for ch in s:
        j = _A38.find(ch)
        if j < 0:
            return None
        n = 38 * n + j
    return ((47055833459 * n) & 0xFFFFFFFFFFFFFFFF) >> 42


class CallHashes:
    """Callsigns seen recently, looked up by their 10, 12 or 22-bit hash. Bounded; oldest forgotten first."""

    def __init__(self, size=2000):
        self.size = size
        self.calls = collections.OrderedDict()       # call -> n22
        self.by = {10: {}, 12: {}, 22: {}}
        self.lock = threading.Lock()

    def save(self, call):
        call = (call or "").strip().upper()
        if len(call) < 3 or call.startswith("<"):
            return
        h = hash22(call)
        if h is None:
            return
        with self.lock:
            self.calls.pop(call, None)
            self.calls[call] = h
            self.by[22][h], self.by[12][h >> 10], self.by[10][h >> 12] = call, call, call
            while len(self.calls) > self.size:
                old, oh = self.calls.popitem(last=False)
                for bits, key in ((22, oh), (12, oh >> 10), (10, oh >> 12)):
                    if self.by[bits].get(key) == old:
                        del self.by[bits][key]

    def lookup(self, bits, h):
        with self.lock:
            return self.by[bits].get(h)


HASHES = CallHashes()       # shared by every live decoder, so calls heard on one band help on the next


def _basecall(call):
    """A standard callsign (one or two prefix characters, a digit, up to three letters) -> 28-bit number, or -1."""
    n = len(call)
    if n < 3:
        return -1
    c6 = None
    if call.startswith("3DA0") and 4 < n <= 7:
        c6 = "3D0" + call[4:]
    elif call.startswith("3X") and call[2:3].isalpha() and n <= 7:
        c6 = "Q" + call[2:]
    elif call[2:3].isdigit() and n <= 6:
        c6 = call
    elif call[1:2].isdigit() and n <= 5:
        c6 = " " + call
    if c6 is None:
        return -1
    c6 = c6.ljust(6)
    i = [_A37.find(c6[0]), _A36.find(c6[1]), _NUM.find(c6[2]), _LET.find(c6[3]), _LET.find(c6[4]), _LET.find(c6[5])]
    if min(i) < 0:
        return -1
    return ((((i[0] * 36 + i[1]) * 10 + i[2]) * 27 + i[3]) * 27 + i[4]) * 27 + i[5]


def _cq_modifier(tok):
    """'CQ nnn' (three digits) or 'CQ a[bcd]' (one to four letters) -> its number, else -1."""
    if tok.isdigit() and len(tok) == 3:
        return int(tok)
    if tok.isalpha() and 1 <= len(tok) <= 4 and tok.isascii():
        m = 0
        for ch in tok:
            m = 27 * m + (ord(ch) - 64)
        return 1000 + m
    return -1


def _callish(s):
    return 3 <= len(s) <= 11 and any(c.isdigit() for c in s) and any(c.isalpha() for c in s) and all(c in _A38 for c in s)


def _pack28(tok, hashes):
    """One callsign field -> (n28, suffix flag), or None."""
    if tok in ("DE", "QRZ", "CQ"):
        return {"DE": 0, "QRZ": 1, "CQ": 2}[tok], 0
    if tok.startswith("CQ "):
        v = _cq_modifier(tok[3:])
        return (3 + v, 0) if v >= 0 else None
    if tok.startswith("<") and tok.endswith(">"):
        tok = tok[1:-1]
    ip, base = 0, tok
    if tok.endswith("/P") or tok.endswith("/R"):
        ip, base = 1, tok[:-2]
    n = _basecall(base)
    if n >= 0:
        if hashes:
            hashes.save(tok)
        return NTOKENS + MAX22 + n, ip
    if _callish(tok):
        if hashes:
            hashes.save(tok)
        return NTOKENS + hash22(tok), 0
    return None


def _packgrid(extra):
    """Grid square, report or acknowledgement -> 16 bits (top bit is the R flag), or None if it is none of these."""
    if extra == "":
        return MAXGRID4 + 1
    if extra in ("RRR", "RR73", "73"):
        return MAXGRID4 + {"RRR": 2, "RR73": 3, "73": 4}[extra]
    if len(extra) == 4 and "A" <= extra[0] <= "R" and "A" <= extra[1] <= "R" and extra[2:].isdigit():
        return ((ord(extra[0]) - 65) * 18 + (ord(extra[1]) - 65)) * 100 + int(extra[2:])
    r = extra.startswith("R") and len(extra) == 4
    rep = extra[1:] if r else extra
    if len(rep) == 3 and rep[0] in "+-" and rep[1:].isdigit():
        dd = int(rep)
        if -30 <= dd <= 99:
            return (MAXGRID4 + 35 + dd) | (0x8000 if r else 0)
    return None


def _is_std(call):
    """A call that fits the 28-bit standard form (optionally with /P or /R)."""
    c = call.strip("<>")
    if c.endswith("/P") or c.endswith("/R"):
        c = c[:-2]
    return _basecall(c) >= 0


def _pack_std(to, de, extra, hashes):
    a, b, g = _pack28(to, hashes), _pack28(de, hashes), _packgrid(extra)
    if a is None or b is None or g is None:
        return None
    if (to == "CQ" or to.startswith("CQ ")) and not _is_std(de):
        return None                                   # a CQ from a compound call needs the type 4 message
    i3 = 2 if (to.endswith("/P") or de.endswith("/P")) else 1
    if i3 == 2 and (to.endswith("/R") or de.endswith("/R")):
        return None
    n29a, n29b = (a[0] << 1) | a[1], (b[0] << 1) | b[1]
    return (n29a << 48) | (n29b << 19) | (g << 3) | i3


def _pack_nonstd(to, de, extra, hashes):
    """Type 4: one call sent in full (up to 11 characters), the other as a 12-bit hash. A call in <> is the hashed
    one; otherwise the non-standard call is sent in full."""
    icq = 1 if to == "CQ" else 0
    if extra not in ("", "RRR", "RR73", "73") or (not icq and len(to.strip("<>")) < 3) or len(de.strip("<>")) < 3:
        return None
    if icq:
        n12, plain, iflip = 0, de, 0
    else:
        if to.startswith("<"):
            plain, hashed, iflip = de, to, 0
        elif de.startswith("<"):
            plain, hashed, iflip = to, de, 1
        elif not _is_std(de):
            plain, hashed, iflip = de, to, 0
        elif not _is_std(to):
            plain, hashed, iflip = to, de, 1
        else:
            plain, hashed, iflip = de, to, 0
        h = hash22(hashed.strip("<>"))
        if h is None:
            return None
        n12 = h >> 10
        if hashes:
            hashes.save(hashed.strip("<>"))
    c = plain.strip("<>")
    if not _callish(c) or (not icq and not _callish(hashed.strip("<>"))):
        return None
    n58 = 0
    for ch in c.rjust(11):
        n58 = 38 * n58 + _A38.find(ch)
    if hashes:
        hashes.save(c)
    nrpt = 0 if icq else {"": 0, "RRR": 1, "RR73": 2, "73": 3}[extra]
    return (n12 << 65) | (n58 << 7) | (iflip << 6) | (nrpt << 4) | (icq << 3) | 4


def _pack_free(text):
    if len(text) > 13 or not all(c in _FULL for c in text):
        return None
    v = 0
    for ch in text.ljust(13):
        v = v * 42 + _FULL.find(ch)
    return v << 6                     # i3 = 0, n3 = 0


def pack(text, hashes=None):
    """Message text -> 77-bit payload (int). Raises ValueError if it cannot be sent as FT8."""
    t = " ".join(str(text).upper().split())
    toks = t.split(" ") if t else []
    if not toks:
        raise ValueError("empty message")
    if toks[0] == "CQ" and len(toks) >= 3 and _cq_modifier(toks[1]) >= 0:
        to, rest = "CQ " + toks[1], toks[2:]
    elif toks[0] == "CQ":
        to, rest = "CQ", toks[1:]
    else:
        to, rest = toks[0], toks[1:]
    if 1 <= len(rest) <= 2:
        de, extra = rest[0], (rest[1] if len(rest) > 1 else "")
        # a non-standard call is sent in full by the type 4 message when there is no grid or report to carry
        prefer4 = extra in ("", "RRR", "RR73", "73") and not to.startswith("CQ ") and (
            not _is_std(de) or (to != "CQ" and not _is_std(to)) or de.startswith("<") or to.startswith("<"))
        p = _pack_nonstd(to, de, extra, hashes) if prefer4 else _pack_std(to, de, extra, hashes)
        if p is None:
            p = _pack_std(to, de, extra, hashes) if prefer4 else _pack_nonstd(to, de, extra, hashes)
        if p is not None:
            return p
    p = _pack_free(t)
    if p is None:
        raise ValueError("not a valid FT8 message: %r" % text)
    return p


def _hashed(hashes, bits, h):
    c = hashes.lookup(bits, h) if hashes else None
    return "<%s>" % c if c else "<...>"


def _unpack28(n28, ip, i3, hashes):
    """-> (text, kind) where kind is 'token', 'call' or 'hash'; None if the field is invalid."""
    if n28 < NTOKENS:
        if n28 <= 2:
            return ("DE", "QRZ", "CQ")[n28], "token"
        if n28 <= 1002:
            return "CQ %03d" % (n28 - 3), "token"
        if n28 <= 532443:
            n, s = n28 - 1003, ""
            for _ in range(4):
                s = _LET[n % 27] + s
                n //= 27
            return "CQ " + s.strip(), "token"
        return None
    n28 -= NTOKENS
    if n28 < MAX22:
        return _hashed(hashes, 22, n28), "hash"
    n = n28 - MAX22
    c = [""] * 6
    for i, (tab, base) in enumerate(((_LET, 27), (_LET, 27), (_LET, 27), (_NUM, 10), (_A36, 36), (_A37, 37))):
        if i < 5:
            c[5 - i] = tab[n % base]
            n //= base
        else:
            if n >= 37:
                return None
            c[0] = tab[n]
    s = "".join(c)
    if s.startswith("3D0") and s[3] != " ":
        call = "3DA0" + s[3:].strip()
    elif s[0] == "Q" and s[1].isalpha():
        call = "3X" + s[1:].strip()
    else:
        call = s.strip()
    if len(call) < 3 or " " in call:
        return None
    if ip:
        if i3 == 1:
            call += "/R"
        elif i3 == 2:
            call += "/P"
        else:
            return None
    if hashes:
        hashes.save(call)
    return call, "call"


def _grid_ok(g):
    return len(g) == 4 and "A" <= g[0] <= "R" and "A" <= g[1] <= "R" and g[2:].isdigit()


def unpack(p77, hashes=None):
    """77-bit payload -> dict(text, type, to, de, extra, grid, report) or None for message types not handled."""
    i3 = p77 & 7
    n3 = (p77 >> 3) & 7
    if i3 in (1, 2):
        n29a, n29b = p77 >> 48, (p77 >> 19) & 0x1FFFFFFF
        ir, ig = (p77 >> 18) & 1, (p77 >> 3) & 0x7FFF
        a = _unpack28(n29a >> 1, n29a & 1, i3, hashes)
        b = _unpack28(n29b >> 1, n29b & 1, i3, hashes)
        if a is None or b is None or b[1] == "token":
            return None
        grid, report = None, None
        if ig < MAXGRID4:
            g = "%s%s%d%d" % (chr(65 + ig // 1800), chr(65 + (ig // 100) % 18), (ig // 10) % 10, ig % 10)
            extra, grid = ("R " + g) if ir else g, g
        elif ig == MAXGRID4:
            return None
        else:
            irpt = ig - MAXGRID4
            if irpt == 1:
                extra = ""
            elif irpt in (2, 3, 4):
                extra = ("RRR", "RR73", "73")[irpt - 2]
            else:
                report = irpt - 35
                extra = ("R" if ir else "") + "%+03d" % report
        text = " ".join(x for x in (a[0], b[0], extra) if x)
        return {"text": text, "type": "std", "to": a[0], "de": b[0], "extra": extra, "grid": grid, "report": report}
    if i3 == 4:
        n12, n58 = p77 >> 65, (p77 >> 7) & ((1 << 58) - 1)
        iflip, nrpt, icq = (p77 >> 6) & 1, (p77 >> 4) & 3, (p77 >> 3) & 1
        s = ""
        for _ in range(11):
            s = _A38[n58 % 38] + s
            n58 //= 38
        if n58:
            return None
        plain = s.strip()
        if len(plain) < 3 or " " in plain:
            return None
        if hashes:
            hashes.save(plain)
        other = _hashed(hashes, 12, n12)
        if icq:
            if n12 or iflip or nrpt:
                return None
            to, de, extra = "CQ", plain, ""
        else:
            to, de = (plain, other) if iflip else (other, plain)
            extra = ("", "RRR", "RR73", "73")[nrpt]
        text = " ".join(x for x in (to, de, extra) if x)
        return {"text": text, "type": "nonstd", "to": to, "de": de, "extra": extra, "grid": None, "report": None}
    if i3 == 0 and n3 == 0:
        v, s = p77 >> 6, ""
        for _ in range(13):
            s = _FULL[v % 42] + s
            v //= 42
        if v:
            return None
        s = s.strip()
        if not s:
            return None
        return {"text": s, "type": "free", "to": None, "de": None, "extra": "", "grid": None, "report": None}
    if i3 == 0 and n3 == 5:
        return {"text": "%018X" % (p77 >> 6), "type": "telemetry", "to": None, "de": None, "extra": "", "grid": None,
                "report": None}
    return None


# ----------------------------------------------------------------------------------------------------- synthesis
def _gfsk_pulse(sps, bt=2.0):
    t = (np.arange(3 * sps) - 1.5 * sps) / sps
    c = math.pi * math.sqrt(2.0 / math.log(2.0))
    from scipy.special import erf
    return 0.5 * (erf(c * bt * (t + 0.5)) - erf(c * bt * (t - 0.5)))


def synth(tones, fs, f0, amp=1.0, iq=True, phase=0.0):
    """Tones -> GFSK waveform (BT 2, as on air) with the lowest tone at f0 Hz. Complex baseband if iq, else real audio.
    fs * 0.16 must be a whole number of samples."""
    sps = int(round(fs * SYMBOL_S))
    if abs(sps - fs * SYMBOL_S) > 1e-6:
        raise ValueError("fs * 0.16 must be a whole number")
    tones = np.asarray(tones, dtype=np.float64)
    p = _gfsk_pulse(sps)
    n = len(tones)
    f = np.zeros((n + 2) * sps)
    ext = np.concatenate(([tones[0]], tones, [tones[-1]]))
    for j, tn in enumerate(ext):
        a = (j - 1) * sps
        lo, hi = max(a, 0), min(a + 3 * sps, len(f))
        f[lo:hi] += tn * p[lo - a:hi - a]
    f = f[sps:(n + 1) * sps]
    ph = phase + 2.0 * np.pi * np.cumsum(f0 + TONE_HZ * f) / fs
    env = np.ones(len(ph))
    r = sps // 8
    ramp = 0.5 * (1 - np.cos(np.pi * np.arange(r) / r))
    env[:r], env[-r:] = ramp, ramp[::-1]
    return amp * env * (np.exp(1j * ph) if iq else np.cos(ph))


# ----------------------------------------------------------------------------------------------------- LDPC decoding
def bp_decode(llr, iters=30):
    """Belief propagation over many codewords at once. llr: (B, 174), positive means bit 1.
    Returns (bits (B, 174) uint8, parity errors (B,))."""
    llr = np.asarray(llr, dtype=np.float64)
    B = llr.shape[0]
    best = np.zeros((B, LDPC_N), dtype=np.uint8)
    errs = np.full(B, LDPC_M, dtype=np.int64)
    if B == 0:
        return best, errs
    act = np.arange(B)
    c2v = np.zeros((B, _N_EDGES))
    L = llr
    for it in range(iters + 1):
        tot = L + c2v[:, _VAR_EDGES].sum(-1)
        hard = (tot > 0).astype(np.uint8)
        hp = np.concatenate((hard, np.zeros((len(hard), 1), dtype=np.uint8)), axis=1)
        e = (hp[:, _CHK_VAR].sum(-1) & 1).sum(-1)
        better = e < errs[act]
        if better.any():
            errs[act[better]] = e[better]
            best[act[better]] = hard[better]
        keep = e > 0
        if it == iters or not keep.any():
            break
        if not keep.all():
            act, L, c2v, tot = act[keep], L[keep], c2v[keep], tot[keep]
        v2c = tot[:, _EDGE_VAR] - c2v
        t = np.tanh(np.clip(-0.5 * v2c, -19.0, 19.0))
        tp = np.concatenate((t, np.ones((len(t), 1))), axis=1)[:, _CHK]          # (b, 83, 7), empty slots are 1
        pre = np.cumprod(np.concatenate((np.ones((len(t), LDPC_M, 1)), tp[:, :, :-1]), axis=2), axis=2)
        suf = np.cumprod(np.concatenate((np.ones((len(t), LDPC_M, 1)), tp[:, :, :0:-1]), axis=2), axis=2)[:, :, ::-1]
        prod = np.clip(pre * suf, -0.999999, 0.999999)
        c2v = (-2.0 * np.arctanh(prod)).reshape(len(t), -1)[:, _CHK_VALID]
    return best, errs


# ----------------------------------------------------------------------------------------------------- decoder
_DATA_SYMS = np.array(list(range(7, 36)) + list(range(43, 72)))
_SYNC = [(36 * g + k, COSTAS[k], k) for g in range(3) for k in range(7)]
_B1 = (np.array([4, 5, 6, 7]), np.array([0, 1, 2, 3]))
_B2 = (np.array([2, 3, 6, 7]), np.array([0, 1, 4, 5]))
_B3 = (np.array([1, 3, 5, 7]), np.array([0, 2, 4, 6]))


class Decoder:
    """Decode every FT8 signal in one 15 s slot of complex baseband.

    fs       sample rate; fs * 0.16 must be a whole number (4000 Hz is plenty and quick)
    f_base   the audio frequency (Hz above the dial) that sits at 0 Hz in the baseband
    fmin/fmax  audio range searched for the lowest tone of a signal
    """

    def __init__(self, fs=4000, f_base=1500.0, fmin=150.0, fmax=3000.0, hashes=None, max_cand=300, iters=30,
                 min_sync=1.6):
        self.fs, self.f_base, self.fmin, self.fmax = int(fs), float(f_base), float(fmin), float(fmax)
        self.sps = int(round(self.fs * SYMBOL_S))
        self.hop = self.sps // 2
        self.nfft = 2 * self.sps
        self.binw = self.fs / self.nfft
        self.hashes = hashes
        self.max_cand, self.iters, self.min_sync = max_cand, iters, min_sync

    def _waterfall(self, x):
        x = np.asarray(x)
        if not np.iscomplexobj(x):
            x = x.astype(np.complex64)
        need = int(SLOT_S * self.fs)
        if len(x) < need:
            x = np.concatenate((x, np.zeros(need - len(x), dtype=x.dtype)))
        fr = np.lib.stride_tricks.sliding_window_view(x[:need], self.sps)[::self.hop]
        X = np.fft.fftshift(np.fft.fft(fr, n=self.nfft, axis=1), axes=1)
        P = (X.real ** 2 + X.imag ** 2).astype(np.float32)
        freqs = self.f_base + (np.arange(self.nfft) - self.nfft // 2) * self.binw
        lo = int(np.searchsorted(freqs, self.fmin))
        hi = int(np.searchsorted(freqs, self.fmax + 7 * TONE_HZ, side="right"))
        return P[:, lo:hi], freqs[lo:hi]

    def decode(self, x, passes=2):
        """x: samples starting at the UTC slot boundary (about 15 s). Returns a list of decode dicts.
        After the first pass every decoded signal is rebuilt and subtracted, and the slot is searched again, which
        finds weaker signals hidden under or beside stronger ones."""
        t_start = time.perf_counter()
        x = np.asarray(x)
        if not np.iscomplexobj(x):
            x = x.astype(np.complex128)
        need = int(SLOT_S * self.fs)
        x = np.concatenate((x[:need], np.zeros(max(0, need - len(x)), dtype=x.dtype))).astype(np.complex128)
        seen, out, ncand = set(), [], 0
        for p in range(passes):
            found, nc = self._pass(x, seen)
            ncand += nc
            out += found
            if not found or p == passes - 1:
                break
            x = x.copy()
            for d in found:
                self._subtract(x, d)
        # unpack in two rounds so a call heard plainly anywhere in the slot names its hashed form everywhere
        res = []
        for d in out:
            u = unpack(d["p77"], self.hashes)
            if u:
                d.update(u)
                res.append(d)
        for d in res:
            if "<...>" in d["text"]:
                d.update(unpack(d["p77"], self.hashes) or {})
        for d in res:
            for k in ("p77", "tones", "i0"):
                del d[k]
        self.last_secs = time.perf_counter() - t_start
        self.last_cands = ncand
        return sorted(res, key=lambda d: d["freq"])

    def _subtract(self, x, d):
        """Rebuild one decoded signal (time and frequency refined, amplitude and phase followed symbol by symbol)
        and take it out of x in place."""
        sps, n = self.sps, NN * self.sps
        ref = synth(d["tones"], self.fs, 0.0)[:n]
        i0, f = int(d["i0"]), d["freq"] - self.f_base
        tt = np.arange(n) / self.fs
        offs = np.arange(-sps // 4, sps // 4 + 1, 8)
        segs = []
        for o in offs:
            a = i0 + o
            seg = np.zeros(n, dtype=np.complex128)
            lo, hi = max(a, 0), min(a + n, len(x))
            if hi > lo:
                seg[lo - a:hi - a] = x[lo:hi]
            segs.append(seg)
        segs = np.array(segs) * np.conj(ref * np.exp(2j * np.pi * f * (tt + i0 / self.fs)))[None, :]
        z = segs.reshape(len(offs), NN, sps).sum(-1)
        best = int(np.argmax(np.abs(z).sum(-1)))
        zb = z[best]
        df = float(np.angle((zb[1:] * np.conj(zb[:-1])).sum())) / (2.0 * np.pi * SYMBOL_S)
        a = i0 + int(offs[best])
        rot = ref * np.exp(2j * np.pi * (f + df) * (tt + i0 / self.fs))
        lo, hi = max(a, 0), min(a + n, len(x))
        if hi <= lo:
            return
        seg = np.zeros(n, dtype=np.complex128)
        seg[lo - a:hi - a] = x[lo:hi]
        g = (seg * np.conj(rot)).reshape(NN, sps).sum(-1) / sps
        g = np.convolve(np.concatenate(([g[0]], g, [g[-1]])), [0.25, 0.5, 0.25], mode="valid")
        gs = np.interp(np.arange(n) / sps - 0.5, np.arange(NN), g.real) + 1j * np.interp(np.arange(n) / sps - 0.5, np.arange(NN), g.imag)
        x[lo:hi] -= (gs * rot)[lo - a:hi - a]

    def _pass(self, x, seen):
        P, freqs = self._waterfall(x)
        nf, nb = P.shape
        noise = float(np.median(P)) + 1e-20
        W = 10.0 * np.log10(P / noise + 1e-3).astype(np.float32)
        pad = 24
        Wp = np.zeros((nf + 2 * pad + 160, nb), dtype=np.float32)
        Wp[pad:pad + nf] = W
        Pp = np.zeros_like(Wp)
        Pp[pad:pad + nf] = P / noise
        valid = np.zeros(len(Wp), dtype=bool)
        valid[pad:pad + nf] = True
        i0s = np.arange(-20, 40)                 # start frame: -1.6 s ... +3.12 s after the boundary
        nk = nb - 14
        if nk <= 0:
            return [], 0
        score = np.zeros((len(i0s), nk), dtype=np.float32)
        count = np.zeros(len(i0s), dtype=np.float32)
        for s, tone, k in _SYNC:
            r0 = pad + i0s[0] + 2 * s
            rows = slice(r0, r0 + len(i0s))
            vc = valid[rows]
            c = Wp[rows, 2 * tone:2 * tone + nk]
            terms = []
            if tone > 0:
                terms.append((Wp[rows, 2 * tone - 2:2 * tone - 2 + nk], vc))
            if tone < 7:
                terms.append((Wp[rows, 2 * tone + 2:2 * tone + 2 + nk], vc))
            if k > 0:
                terms.append((Wp[r0 - 2:r0 - 2 + len(i0s), 2 * tone:2 * tone + nk], vc & valid[r0 - 2:r0 - 2 + len(i0s)]))
            if k < 6:
                terms.append((Wp[r0 + 2:r0 + 2 + len(i0s), 2 * tone:2 * tone + nk], vc & valid[r0 + 2:r0 + 2 + len(i0s)]))
            for nbr, v in terms:
                score += (c - nbr) * v[:, None]
                count += v
        score /= np.maximum(count, 1.0)[:, None]
        peak = score >= ndimage.maximum_filter(score, size=(3, 3), mode="constant", cval=-1e9)
        ii, kk = np.nonzero(peak & (score > self.min_sync))
        if len(ii) == 0:
            return [], 0
        order = np.argsort(-score[ii, kk])[:self.max_cand]
        ii, kk = ii[order], kk[order]
        rows0 = pad + i0s[ii]
        # soft bits: the strongest tone among those meaning 1, minus the strongest among those meaning 0 (in dB)
        r = rows0[:, None, None] + 2 * _DATA_SYMS[None, :, None]
        c = kk[:, None, None] + 2 * np.array(GRAY)[None, None, :]
        M = Wp[r, c]                                           # (B, 58, 8): index = the 3-bit value
        llr = np.stack([M[:, :, b1].max(-1) - M[:, :, b0].max(-1) for b1, b0 in (_B1, _B2, _B3)], axis=-1)
        llr = llr.reshape(len(ii), LDPC_N)
        var = llr.var(axis=1, keepdims=True)
        llr = llr * np.sqrt(24.0 / np.maximum(var, 1e-6))
        bits, errs = bp_decode(llr, self.iters)
        out = []
        for j in np.nonzero(errs == 0)[0]:
            b = bits[j]
            if not b.any():
                continue
            a91 = bits_to_int(b[:LDPC_K])
            p77 = a91 >> 14
            if crc77(p77) != (a91 & 0x3FFF):
                continue
            if p77 in seen:
                continue
            seen.add(p77)
            tones = encode(p77)
            rr = rows0[j] + 2 * np.arange(NN)
            sig = Pp[rr, kk[j] + 2 * tones]
            ok = valid[rr]
            if not ok.any():
                continue
            # power is in units of the median bin; for noise alone the mean bin is 1/ln 2 of the median
            s_mean = float(sig[ok].mean()) * math.log(2.0)
            snr = 10.0 * math.log10(max(s_mean - 1.0, 1e-3)) + 10.0 * math.log10(TONE_HZ / 2500.0)
            out.append({"p77": p77, "freq": round(float(freqs[kk[j]]), 1), "dt": round(float(i0s[ii[j]]) * self.hop / self.fs - START_S, 2),
                        "snr": int(round(max(-30.0, min(40.0, snr)))), "sync": round(float(score[ii[j], kk[j]]), 2),
                        "tones": tones, "i0": int(i0s[ii[j]]) * self.hop})
        return out, len(ii)


def info(d):
    """Pull the useful parts out of a decode: who calls, who is called, a grid square, whether it is a CQ."""
    to, de = d.get("to") or "", d.get("de") or ""
    cq = to == "CQ" or to.startswith("CQ ")
    call = de.strip("<>") if de and de != "<...>" else None
    return {"cq": cq, "call": call, "to": None if cq else (to.strip("<>") if to and to != "<...>" else None),
            "grid": d.get("grid")}


# ----------------------------------------------------------------------------------------------------- live tap
class Ft8Tap:
    """Live FT8 on one band. Takes the 48 kHz complex channel centred 1500 Hz above the dial (see datalink.Channel),
    cuts it to 4 kHz, collects the samples of each UTC 15 s slot and decodes the slot on a worker thread.
    process() returns the decodes that finished since the last call; it never waits for a decode."""

    FS_IN = 48000
    FS = 4000

    def __init__(self, dial, band="", hashes=HASHES, clock=time.time, mode="FT8"):
        self.dial, self.band, self.mode = float(dial), band, mode
        self.clock = clock
        D = self.FS_IN // self.FS
        self.dec = dsp.FirDecimator(dsp.lowpass_taps(1550.0, 2400.0, self.FS_IN, 60.0, mult=D), D)
        self.decoder = Decoder(self.FS, 1500.0, hashes=hashes)
        self.rest = np.zeros(0, dtype=np.complex64)
        self.t_next = None                      # wall-clock time of the next 4 kHz sample
        self.slot = None                        # start time of the slot being filled
        self.buf = np.zeros(int(SLOT_S * self.FS), dtype=np.complex64)
        self.first = None                       # earliest filled sample index in the slot
        self.filled = 0
        self.q = queue.Queue(maxsize=2)
        self.done = collections.deque()
        self.fresh = False
        self.last = None                        # summary of the last decoded slot
        self.closed = False
        self.th = threading.Thread(target=self._work, name="ft8", daemon=True)
        self.th.start()

    def close(self):
        self.closed = True
        try:
            self.q.put_nowait(None)
        except queue.Full:
            pass

    def _work(self):
        while True:
            job = self.q.get()
            if job is None or self.closed:
                return
            slot, x = job
            try:
                res = self.decoder.decode(x)
            except Exception:                   # a bad slot must never stop the decoder
                res = []
            stamp = time.strftime("%H%M%S", time.gmtime(slot))
            for d in res:
                d.update(info(d))
                d.update({"t": slot, "utc": stamp, "mode": self.mode, "band": self.band, "dial": self.dial,
                          "f": self.dial + d["freq"]})
                self.done.append(d)
            self.last = {"t": slot, "utc": stamp, "n": len(res), "secs": round(getattr(self.decoder, "last_secs", 0.0), 2)}
            self.fresh = True

    def _flush(self):
        """The slot is over: hand it to the worker if enough of it was heard."""
        if self.slot is not None and self.first is not None and self.first <= 4.0 * self.FS and self.filled > 9.0 * self.FS:
            try:
                self.q.put_nowait((self.slot, self.buf.copy()))
            except queue.Full:
                pass                            # decoding is behind: skip this slot rather than pile up
        self.buf[:] = 0
        self.first, self.filled = None, 0

    def process(self, x48):
        now = self.clock()
        x = np.concatenate((self.rest, np.asarray(x48, dtype=np.complex64)))
        n = (len(x) // 12) * 12
        self.rest = x[n:]
        y = self.dec.process(x[:n]) if n else np.zeros(0, dtype=np.complex64)
        m = len(y)
        if m:
            end = now
            if self.t_next is None or abs(self.t_next + m / self.FS - end) > 1.0:
                self.t_next = end - m / self.FS          # first chunk, or a gap (retune, stall): line up again
            else:
                self.t_next += 0.02 * (end - (self.t_next + m / self.FS))    # follow the wall clock slowly
            t0 = self.t_next
            self.t_next = t0 + m / self.FS
            pos = 0
            while pos < m:
                t = t0 + pos / self.FS
                slot = math.floor(t / SLOT_S + 1e-9) * SLOT_S
                if self.slot is None or slot != self.slot:
                    if self.slot is not None:
                        self._flush()
                    self.slot = slot
                i = int(round((t - slot) * self.FS))
                take = min(m - pos, len(self.buf) - i)
                if take <= 0:
                    pos += 1
                    continue
                self.buf[i:i + take] = y[pos:pos + take]
                if self.first is None:
                    self.first = i
                self.filled += take
                pos += take
        out = []
        while self.done:
            out.append(self.done.popleft())
        return out
