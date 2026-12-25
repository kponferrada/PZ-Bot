"""Join / leave line parsing in player_tracker (Logs/*_user.txt).

The token before the name is the connection's IDStr: the SteamID in Steam mode,
`<id>(owner=<id>)` for split-screen, and the player's IP without Steam. The IP
lines are copied from a 42.22 server log; a digits-only pattern missed them and
no join or leave was posted.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

import player_tracker as pt  # noqa: E402

STAMP = "[30-11-26 00:49:35.445]"


@pytest.mark.parametrize("ident", [
    "76561198000000001",                              # Steam
    "76561198000000002(owner=76561198000000001)",     # split-screen
    "127.0.0.1",                                      # no Steam (42.22 log)
    "203.0.113.7",
    "::ffff:203.0.113.7",                             # IPv6-mapped
])
def test_join_and_leave_match_any_id(ident):
    joined = pt._CONNECTED_RE.match(f'{STAMP} {ident} "client1" fully connected (7995,11414,0).')
    left = pt._DISCONNECTED_RE.match(f'{STAMP} {ident} "client1" disconnected player (7995,11414,0).')
    tried = pt._ATTEMPTING_RE.match(f'{STAMP} {ident} "client1" attempting to join.')
    assert joined and joined.group(1) == "client1"
    assert left and left.group(1) == "client1"
    assert tried and tried.group(1) == "client1"


def test_name_with_spaces_and_quotes_kept():
    m = pt._CONNECTED_RE.match(f'{STAMP} 127.0.0.1 "Juan dela Cruz" fully connected (1,2,0).')
    assert m.group(1) == "Juan dela Cruz"


@pytest.mark.parametrize("line", [
    f'{STAMP} 127.0.0.1 "client1" allowed to join.',
    f'{STAMP} 127.0.0.1 "client1" attempting to join used queue.',
    f'{STAMP} Connection disconnect index=0 guid=123 id=127.0.0.1.',
    f'{STAMP} user client1 died at (1, 2, 0) (non pvp).',
])
def test_other_lines_are_not_joins_or_leaves(line):
    assert not pt._CONNECTED_RE.match(line)
    assert not pt._DISCONNECTED_RE.match(line)
