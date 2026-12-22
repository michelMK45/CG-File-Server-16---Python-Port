"""Menu -> app records: their format and parser (SERVER16_Menu.asi appends them to menu_out.txt).

Shared by the cgfs-ingame project (tools/recordscan.py, the original) and the CG Server 16 app
(server16_py/ingame_recordscan.py, a byte-identical copy: keep them in sync; cgfs-ingame's
tests/test_repo_copies.py checks it). Self-contained: standard library only, Python 3.9+.

  CGFS16OUT|v1|<seq>|STADIUM=<index>:<text>|SCOREBOARD=...|...|END
A record still being written does not end in |END; the newest one has the highest seq.
"""
import re

RECORD = re.compile(rb'CGFS16OUT\|v1\|(\d+)\|((?:[A-Z][A-Z0-9_]*=-?\d+:[^|\x00\r\n]*\|)*)END')


def parse(buf):
    """[(seq, {NAME: (index, text)})] of the complete records in buf."""
    out = []
    for m in RECORD.finditer(buf):
        fields = {}
        for part in m.group(2).split(b'|')[:-1]:
            name, _, rest = part.partition(b'=')
            index, _, text = rest.partition(b':')
            fields[name.decode()] = (int(index), text.decode('utf-8', 'replace'))
        out.append((int(m.group(1)), fields))
    return out


def newest(records):
    return max(records, key=lambda r: r[0]) if records else None
