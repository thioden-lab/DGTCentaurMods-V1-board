#!/usr/bin/env python3
"""Rebuild dgtcentaurmods_1.3.3+v1epd8.1_armhf.deb from the official 1.3.3 deb.

Usage (from anywhere):
    python3 tools/repack-patched-deb.py [path/to/dgtcentaurmods_1.3.3_armhf.deb]

Download the official armhf 1.3.3 package from the DGTCentaurMods GitHub
releases page and either pass its path, set UPSTREAM_DEB, or place it at
upstream/dgtcentaurmods_1.3.3_armhf.deb. The rebuilt package is written to
release/dgtcentaurmods_1.3.3+v1epd8.1_armhf.deb.

Only these package payload changes are made:
  * opt/DGTCentaurMods/display/epaper_driver.py  (V1 wrapper: init before
                                                  every refresh, queued clear,
                                                  RLock, large-region refresh)
  * opt/DGTCentaurMods/display/epd2in9.py        (added, patched Waveshare V1
                                                  driver with streaming SPI and
                                                  waveform-completion wait)
  * opt/DGTCentaurMods/test_epd_v1.py            (added, panel smoke test)
  * opt/DGTCentaurMods/board/board.py            (upstream 1.3.3 base; key
                                                  callback protection + faster poll)
  * opt/DGTCentaurMods/game/menu.py              (upstream 1.3.3 base; None
                                                  menu guard + complete menu
                                                  drawn before refresh)
  * opt/DGTCentaurMods/display/epaper.py         (upstream 1.3.3 base; avoid
                                                  double refresh on clear +
                                                  faster poll)
  * DEBIAN postinst                              (always keep/restore the
                                                  original 32-bit ARM Stockfish
                                                  engine; the bundled aarch64
                                                  engine cannot run on 32-bit OS)
  * drops opt/DGTCentaurMods/engines/stockfish_pi (dead 47 MB aarch64 binary;
                                                  makes the deb ~6.8 MB)
  * DEBIAN control Version/Description metadata updated

Archive ownership is normalized to root:root (0:0), matching the official deb.
"""
import copy
import hashlib
import io
import os
import shutil
import tarfile
import tempfile
import time
import lzma
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PATCH_DIR = ROOT / 'patches'
_upstream = os.environ.get('UPSTREAM_DEB') or (sys.argv[1] if len(sys.argv) > 1 else '')
UPSTREAM = Path(_upstream) if _upstream else ROOT / 'upstream' / 'dgtcentaurmods_1.3.3_armhf.deb'
OUT = ROOT / 'release' / 'dgtcentaurmods_1.3.3+v1epd8.1_armhf.deb'

# Patched copies of board.py/menu.py/epaper.py are based on the exact files
# shipped in the official 1.3.3 .deb, NOT the newer GitHub source tree (the
# source tree imports modules such as display.ui_components that the 1.3.3
# package does not ship).
POSTINST_PATCH = PATCH_DIR / 'postinst'
PATCHES = {
    './opt/DGTCentaurMods/display/epaper_driver.py': PATCH_DIR / 'epaper_driver.py',
    './opt/DGTCentaurMods/display/epd2in9.py': PATCH_DIR / 'epd2in9.py',
    './opt/DGTCentaurMods/test_epd_v1.py': PATCH_DIR / 'test_epd_v1.py',
    './opt/DGTCentaurMods/board/board.py': PATCH_DIR / 'board.py',
    './opt/DGTCentaurMods/game/menu.py': PATCH_DIR / 'menu.py',
    './opt/DGTCentaurMods/display/epaper.py': PATCH_DIR / 'epaper.py',
}
REPLACE_DATA = {
    './opt/DGTCentaurMods/display/epaper_driver.py',
    './opt/DGTCentaurMods/board/board.py',
    './opt/DGTCentaurMods/game/menu.py',
    './opt/DGTCentaurMods/display/epaper.py',
}
ADD_DATA = {
    './opt/DGTCentaurMods/display/epd2in9.py',
    './opt/DGTCentaurMods/test_epd_v1.py',
}
# The official armhf package bundles a 47 MB aarch64 Stockfish binary that
# cannot run on 32-bit Raspberry Pi OS (and used to overwrite the original
# Centaur's 32-bit engine). The patched postinst already skipped it; dropping
# it from the payload makes the redistributable deb ~8 MB instead of ~28 MB.
DROP_DATA = {
    './opt/DGTCentaurMods/engines/stockfish_pi',
}


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def parse_ar(path):
    members = []
    with open(path, 'rb') as f:
        magic = f.read(8)
        if magic != b'!<arch>\n':
            raise ValueError(f'not an ar archive: {path}')
        while True:
            hdr = f.read(60)
            if not hdr:
                break
            if len(hdr) != 60 or hdr[58:60] != b'`\n':
                raise ValueError('bad ar member header')
            raw_name = hdr[:16].decode('ascii')
            name = raw_name.strip().rstrip('/')
            mtime = int(hdr[16:28].decode('ascii').strip() or '0')
            uid = int(hdr[28:34].decode('ascii').strip() or '0')
            gid = int(hdr[34:40].decode('ascii').strip() or '0')
            mode = int(hdr[40:48].decode('ascii').strip() or '0', 8)
            size = int(hdr[48:58].decode('ascii').strip() or '0')
            data = f.read(size)
            if len(data) != size:
                raise ValueError('truncated ar member')
            if size % 2:
                pad = f.read(1)
                if pad != b'\n':
                    raise ValueError('bad ar padding')
            members.append({'name': name, 'mtime': mtime, 'uid': uid, 'gid': gid,
                            'mode': mode, 'size': size, 'data': data})
    return members


def write_ar(path, members):
    path = Path(path)
    with open(path, 'wb') as f:
        f.write(b'!<arch>\n')
        for m in members:
            name = m['name'].encode('ascii')
            if len(name) > 16:
                raise ValueError('ar name too long')
            data = m['data']
            hdr = (f'{m["name"]:<16}{m["mtime"]:<12}{m["uid"]:<6}{m["gid"]:<6}'
                   f'{m["mode"]:o}{"":<{8-len(format(m["mode"], "o"))}}'
                   f'{len(data):<10}`\n').encode('ascii')
            assert len(hdr) == 60, (len(hdr), hdr)
            f.write(hdr)
            f.write(data)
            if len(data) % 2:
                f.write(b'\n')


def rewrite_tar_xz(src_xz, dst_xz, replacements, additions, drops=()):
    """Copy all members preserving metadata; replace/add/drop regular files as root:root."""
    with tarfile.open(src_xz, 'r:xz') as tin, \
            tarfile.open(dst_xz, 'w:xz', format=tarfile.GNU_FORMAT) as tout:
        seen = set()
        for member in tin:
            name = member.name
            seen.add(name)
            if name in drops:
                continue
            if name in replacements:
                data, mode, mtime = replacements[name]
                ti = tarfile.TarInfo(name)
                ti.size = len(data)
                ti.mode = mode
                ti.uid = 0
                ti.gid = 0
                ti.uname = 'root'
                ti.gname = 'root'
                ti.mtime = mtime
                ti.type = tarfile.REGTYPE
                tout.addfile(ti, io.BytesIO(data))
            else:
                ti = copy.copy(member)
                if member.isfile():
                    src = tin.extractfile(member)
                    if src is None:
                        raise ValueError(f'cannot read member {name}')
                    tout.addfile(ti, src)
                else:
                    tout.addfile(ti)
        for name, (data, mode, mtime) in additions.items():
            if name in seen:
                raise ValueError(f'addition already exists: {name}')
            ti = tarfile.TarInfo(name)
            ti.size = len(data)
            ti.mode = mode
            ti.uid = 0
            ti.gid = 0
            ti.uname = 'root'
            ti.gname = 'root'
            ti.mtime = mtime
            ti.type = tarfile.REGTYPE
            tout.addfile(ti, io.BytesIO(data))


def read_members(tar_xz):
    out = {}
    with tarfile.open(tar_xz, 'r:xz') as tf:
        for m in tf.getmembers():
            data = tf.extractfile(m).read() if m.isfile() else None
            out[m.name] = {
                'type': m.type, 'mode': m.mode, 'uid': m.uid, 'gid': m.gid,
                'uname': m.uname, 'gname': m.gname, 'mtime': m.mtime,
                'linkname': m.linkname, 'size': m.size, 'sha256': sha256(data) if data is not None else None,
                'data': data,
            }
    return out


def main():
    if not UPSTREAM.is_file():
        raise SystemExit(f'missing upstream deb: {UPSTREAM}')
    for name, path in PATCHES.items():
        if not path.is_file():
            raise SystemExit(f'missing patch input: {path}')
    if not POSTINST_PATCH.is_file():
        raise SystemExit(f'missing patch input: {POSTINST_PATCH}')

    work = Path(tempfile.mkdtemp(prefix='dgt_repack_'))
    try:
        upstream_ar = parse_ar(UPSTREAM)
        if [m['name'] for m in upstream_ar] != ['debian-binary', 'control.tar.xz', 'data.tar.xz']:
            raise SystemExit('unexpected upstream ar member list')
        ar_by_name = {m['name']: m for m in upstream_ar}

        src_control = work / 'control.upstream.tar.xz'
        src_data = work / 'data.upstream.tar.xz'
        src_control.write_bytes(ar_by_name['control.tar.xz']['data'])
        src_data.write_bytes(ar_by_name['data.tar.xz']['data'])

        # Build updated control file and patched maintainer script.
        postinst_bytes = POSTINST_PATCH.read_bytes()
        if b'engine_elf_class' not in postinst_bytes or b'Skipping incompatible 64-bit' not in postinst_bytes:
            raise SystemExit('postinst patch content check failed')
        with tarfile.open(src_control, 'r:xz') as tf:
            ctrl_member = tf.getmember('./control')
            ctrl_bytes = tf.extractfile(ctrl_member).read()
            postinst_member = tf.getmember('./postinst')
        old_ctrl = ctrl_bytes.decode('utf-8')
        new_ctrl = old_ctrl.replace('Version: 1.3.3\n', 'Version: 1.3.3+v1epd8.1\n', 1)
        old_desc = ('Description: DGT Centaur Mods is a set of new features '
                    'to the DGT Centaur computer chess board.\n')
        new_desc = old_desc + (' Includes the patched Waveshare V1 (SSD1608/IL3820) '
                               'e-paper driver for HINK-E029A01 panels, serializes '
                               'panel access, waits for each display waveform to complete, and keeps the '
                               'original 32-bit ARM Stockfish engine on armhf. The bundled '
                               'incompatible aarch64 Stockfish binary is omitted.\n')
        if new_ctrl == old_ctrl or old_desc not in old_ctrl:
            raise SystemExit('failed to update control metadata')
        new_ctrl = new_ctrl.replace(old_desc, new_desc, 1)
        if 'Version: 1.3.3+v1epd8.1\n' not in new_ctrl:
            raise SystemExit('version replacement failed')

        ctrl_now = int(time.time())
        src_control_modified = work / 'control.new.tar.xz'
        rewrite_tar_xz(src_control, src_control_modified,
                       replacements={'./control': (new_ctrl.encode('utf-8'),
                                                   ctrl_member.mode, ctrl_now),
                                     './postinst': (postinst_bytes,
                                                    postinst_member.mode, ctrl_now)},
                       additions={})

        # Build updated data tar.
        now = int(time.time())
        replacements = {}
        for name in REPLACE_DATA:
            path = PATCHES[name]
            replacements[name] = (path.read_bytes(), 0o644, now)
        additions = {}
        for name in ADD_DATA:
            path = PATCHES[name]
            additions[name] = (path.read_bytes(), 0o644, now)
        src_data_modified = work / 'data.new.tar.xz'
        rewrite_tar_xz(src_data, src_data_modified,
                       replacements=replacements, additions=additions,
                       drops=DROP_DATA)

        # Keep debian-binary byte-for-byte from upstream; rebuild control/data.
        deb_members = [
            dict(ar_by_name['debian-binary']),
            {'name': 'control.tar.xz', 'mtime': now, 'uid': 0, 'gid': 0,
             'mode': 0o100644, 'size': src_control_modified.stat().st_size,
             'data': src_control_modified.read_bytes()},
            {'name': 'data.tar.xz', 'mtime': now, 'uid': 0, 'gid': 0,
             'mode': 0o100644, 'size': src_data_modified.stat().st_size,
             'data': src_data_modified.read_bytes()},
        ]
        OUT.parent.mkdir(parents=True, exist_ok=True)
        write_ar(OUT, deb_members)

        # ------------------------------------------------------------------
        # Validation
        # ------------------------------------------------------------------
        new_ar = parse_ar(OUT)
        if [m['name'] for m in new_ar] != ['debian-binary', 'control.tar.xz', 'data.tar.xz']:
            raise SystemExit('new ar member order wrong')
        if new_ar[0]['data'] != b'2.0\n':
            raise SystemExit('debian-binary wrong')
        new_map = {m['name']: m for m in new_ar}
        v_ctrl = work / 'control.verify.tar.xz'
        v_data = work / 'data.verify.tar.xz'
        v_ctrl.write_bytes(new_map['control.tar.xz']['data'])
        v_data.write_bytes(new_map['data.tar.xz']['data'])

        # Verify xz streams decompress cleanly.
        for p in (v_ctrl, v_data):
            with lzma.open(p, 'rb') as f:
                while f.read(1024 * 1024):
                    pass

        up_ctrl = read_members(src_control)
        new_ctrl_m = read_members(v_ctrl)
        if set(up_ctrl) != set(new_ctrl_m):
            raise SystemExit('control member names changed')
        for name in up_ctrl:
            if name == './control':
                if new_ctrl_m[name]['data'] != new_ctrl.encode('utf-8'):
                    raise SystemExit('control content mismatch')
                for field in ('type', 'mode', 'uid', 'gid', 'uname', 'gname'):
                    if new_ctrl_m[name][field] != up_ctrl[name][field]:
                        raise SystemExit(f'control metadata changed: {field}')
            elif name == './postinst':
                if new_ctrl_m[name]['data'] != postinst_bytes:
                    raise SystemExit('postinst content mismatch')
                for field in ('type', 'mode', 'uid', 'gid', 'uname', 'gname'):
                    if new_ctrl_m[name][field] != up_ctrl[name][field]:
                        raise SystemExit(f'postinst metadata changed: {field}')
            else:
                if new_ctrl_m[name] != up_ctrl[name]:
                    raise SystemExit(f'unexpected control change: {name}')

        up_data = read_members(src_data)
        new_data = read_members(v_data)
        expected_added = ADD_DATA
        expected_replaced = REPLACE_DATA
        expected_dropped = DROP_DATA
        if set(new_data) - set(up_data) != expected_added:
            raise SystemExit(f'added member set wrong: {set(new_data) - set(up_data)}')
        if set(up_data) - set(new_data) != expected_dropped:
            raise SystemExit(f'removed member set wrong: {set(up_data) - set(new_data)}')

        for name, old in up_data.items():
            if name in expected_dropped:
                if name in new_data:
                    raise SystemExit(f'dropped member still present: {name}')
                continue
            new = new_data[name]
            if name in expected_replaced:
                local = PATCHES[name].read_bytes()
                if new['data'] != local:
                    raise SystemExit(f'replacement content mismatch: {name}')
                for field in ('type', 'mode', 'uid', 'gid', 'uname', 'gname'):
                    if new[field] != old[field]:
                        raise SystemExit(f'replacement metadata changed {name}: {field}')
            else:
                for field in ('type', 'mode', 'uid', 'gid', 'uname', 'gname', 'mtime', 'linkname', 'size', 'sha256'):
                    if new[field] != old[field]:
                        raise SystemExit(f'unexpected change {name}: {field}: {old[field]!r} -> {new[field]!r}')

        for name in expected_added:
            new = new_data[name]
            local = PATCHES[name].read_bytes()
            if new['data'] != local:
                raise SystemExit(f'added file content mismatch: {name}')
            if (new['type'], new['mode'], new['uid'], new['gid'], new['uname'], new['gname']) != \
                    (tarfile.REGTYPE, 0o644, 0, 0, 'root', 'root'):
                raise SystemExit(f'added file metadata wrong: {name}')
        for name, m in new_data.items():
            if m['uid'] != 0 or m['gid'] != 0 or m['uname'] != 'root' or m['gname'] != 'root':
                raise SystemExit(f'non-root ownership: {name}')

        # Smoke-check embedded patched files compile as Python syntax.
        import py_compile
        for name, path in PATCHES.items():
            compiled = work / (hashlib.sha1(name.encode()).hexdigest() + '.py')
            compiled.write_bytes(new_data[name]['data'])
            py_compile.compile(str(compiled), doraise=True)

        print(f'built {OUT} ({OUT.stat().st_size} bytes)')
        print(f'control entries: {len(new_ctrl_m)}; data entries: {len(new_data)}')
        print(f'replaced: {sorted(expected_replaced)}')
        print(f'added:    {sorted(expected_added)}')
        print(f'dropped:  {sorted(expected_dropped)}')
        print(f'upstream unchanged members verified: {len(new_data) - len(expected_replaced) - len(expected_added)}')
        print(f'sha256: {hashlib.sha256(OUT.read_bytes()).hexdigest()}')
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == '__main__':
    main()
