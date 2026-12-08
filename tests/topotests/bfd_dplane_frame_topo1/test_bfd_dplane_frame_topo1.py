#!/usr/bin/env python
# SPDX-License-Identifier: ISC
#
# test_bfd_dplane_frame_topo1.py
#
# Copyright (c) 2026 by Ruben Herold
#

"""
Test that bfdd copes with a data plane that sends its messages in pieces or
with a bad length.

r1's bfdd listens for data planes (the socket of an accepted connection
blocks). A data plane that stops in the middle of a message must not stop the
daemon, and a message that is shorter than its own header must end the
connection and not make the daemon spin.
"""

import os
import re
import sys

import pytest

CWD = os.path.dirname(os.path.realpath(__file__))
sys.path.append(os.path.join(CWD, "../"))

# pylint: disable=C0413
from lib import topotest
from lib.topogen import Topogen, TopoRouter, get_topogen

pytestmark = [pytest.mark.bfdd]

DPLANE_PORT = 50703

# A header: version 1, zero, type 255 (nobody handles it), id 0, length.
HEADER = "b'\\x01\\x00\\x00\\xff\\x00\\x00' + ({}).to_bytes(2, 'big')"


def setup_module(mod):
    tgen = Topogen({"s1": ("r1",)}, mod.__name__)
    tgen.start_topology()

    tgen.gears["r1"].load_frr_config(
        daemons=[
            (TopoRouter.RD_ZEBRA, None),
            (
                TopoRouter.RD_BFD,
                "--dplaneaddr ipv4:127.0.0.1:{}".format(DPLANE_PORT),
            ),
        ],
    )

    tgen.start_router()


def teardown_module(_mod):
    get_topogen().stop_topology()


def _skip_on_failure():
    tgen = get_topogen()
    if tgen.routers_have_failure():
        pytest.skip(tgen.errors)


def _input_messages():
    "How many messages bfdd read from the data plane, '' if it does not answer."
    out = get_topogen().gears["r1"].run("timeout 5 vtysh -c 'show bfd distributed'")
    m = re.search(r"Input messages:\s+(\d+)", out)
    return int(m.group(1)) if m else ""


def _expect(func, want, why):
    _, result = topotest.run_and_expect(func, want, count=20, wait=3)
    assert result == want, "{}: got {}, expected {}".format(why, result, want)


def test_message_in_pieces_does_not_block():
    "A peer that stops in the middle of a header does not stop bfdd."
    _skip_on_failure()

    r1 = get_topogen().gears["r1"]

    # Four bytes of an eight byte header, the rest five seconds later.
    script = (
        "import socket, time; h = {}; "
        "s = socket.create_connection(('127.0.0.1', {})); "
        "s.sendall(h[:4]); time.sleep(5); s.sendall(h[4:]); time.sleep(5)"
    ).format(HEADER.format(8), DPLANE_PORT)
    r1.run('nohup python3 -c "{}" >/dev/null 2>&1 &'.format(script))

    # bfdd answers while the message is incomplete (and does not count it).
    _expect(_input_messages, 0, "bfdd with half a header")
    # and counts it once the rest is there.
    _expect(_input_messages, 1, "bfdd with the whole message")


def test_length_below_header_closes_the_connection():
    "A header that says it is shorter than a header ends the connection."
    _skip_on_failure()

    r1 = get_topogen().gears["r1"]

    script = (
        "import socket; h = {}; "
        "s = socket.create_connection(('127.0.0.1', {})); "
        "s.settimeout(8); s.sendall(h); "
        "print('closed' if s.recv(1) == b'' else 'open')"
    ).format(HEADER.format(0), DPLANE_PORT)
    out = r1.run('timeout 12 python3 -c "{}"'.format(script))

    assert "closed" in out, "bfdd kept a connection that sent length 0: {}".format(out)
    # and still answers
    _expect(lambda: _input_messages() != "", True, "bfdd answering")


def test_memory_leak():
    "Run the memory leak test and report results."
    tgen = get_topogen()
    if not tgen.is_memleak_enabled():
        pytest.skip("Memory leak test/report is disabled")

    tgen.report_memory_leaks()


if __name__ == "__main__":
    args = ["-s"] + sys.argv[1:]
    sys.exit(pytest.main(args))
