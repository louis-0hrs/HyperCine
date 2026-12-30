#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Fail-closed original SDK sequence and hold-band packet gate (#46).

Every corpus artifact is consumed from the one bounded snapshot whose pin was
checked, and the encoder child receives staged copies of the verified input
bytes. A replacement after verification therefore cannot reach the parser,
the trace comparison or the child process.
"""
import argparse
import hashlib
import json
import shutil
import subprocess
import tempfile
import sys
from pathlib import Path
from p6_output_paths import read_bounded
from p6_writer_parity import parse_transfer_index, sha_file, first_diff
from sdk_gap_corpus import PROFILES, FROZEN, packet_tables, sample
from verify_windows_sdk_corpus import (MAX_ARTIFACT_BYTES, MAX_METADATA_BYTES,
                                       MAX_PACKET_BYTES, _hash_artifact, _read_snapshot,
                                       class_budget)

# Tool budgets, not CFHD format maxima.
MAX_INDEX_BYTES = 8 * 1024 * 1024
MAX_INPUT_STAGING_BYTES = 1024 * 1024 * 1024
# Only the gap gate also retains verified reference packets on disk.
MAX_PACKET_STAGING_BYTES = 256 * 1024 * 1024
MAX_STAGING_BYTES = MAX_INPUT_STAGING_BYTES + MAX_PACKET_STAGING_BYTES


def _artifact(root, rel, index):
    """Validate one caller-supplied selector before any path or index use."""
    if not isinstance(rel,str) or rel.startswith(('/',chr(92))) or '..' in Path(rel).parts or ':' in rel or chr(92) in rel:
        raise ValueError('unsafe corpus artifact path')
    path = root/rel
    if root.resolve() not in path.resolve().parents: raise ValueError('artifact escapes corpus')
    if rel not in index: raise ValueError('artifact absent from transfer index: '+rel)
    return path


def _declared_pin(root, rel, index, label):
    """Validate the selector and refuse a declaration the tool cannot afford.

    An index record may claim up to twenty decimal digits, so its declared size
    must never become the read budget. The tool's own artifact ceiling decides
    what is admissible, and it is checked before the artifact is opened.
    """
    path = _artifact(root, rel, index)
    size, digest = index[rel]
    maximum = class_budget(path.relative_to(root).as_posix(), MAX_ARTIFACT_BYTES)
    if type(size) is not int or not 0 <= size <= maximum:
        raise SystemExit(label + ' exceeds the artifact byte budget')
    return path, size, digest, maximum


def _pinned_snapshot(root, rel, index, label):
    """Return the one bounded read whose length and SHA-256 are pinned."""
    path, size, digest, maximum = _declared_pin(root, rel, index, label)
    try:
        data = _read_snapshot(root, path.relative_to(root).as_posix(),
                              maximum, exact=size)
    except ValueError:
        raise SystemExit(label + ' byte length mismatch') from None
    actual = hashlib.sha256(data).hexdigest()
    if actual != digest:
        raise SystemExit('%s hash mismatch (%s): expected %s actual %s'
                         % (label, path.name, digest, actual))
    return path, data


def verified(root, rel, index):
    """Verify one corpus artifact without retaining or returning its bytes.

    An inventory pass visits every indexed file. Hashing it in one snapshot
    would allocate each artifact in full, so the pinned bytes are streamed and
    only their digest is kept.
    """
    path, size, digest, maximum = _declared_pin(root, rel, index, 'corpus artifact')
    try:
        actual = _hash_artifact(root, path.relative_to(root).as_posix(),
                                maximum, exact=size)
    except ValueError:
        raise SystemExit('corpus artifact byte length mismatch') from None
    if actual != digest:
        raise SystemExit('corpus artifact hash mismatch (%s): expected %s actual %s'
                         % (path.name, digest, actual))
    return path


def verified_bytes(root, rel, index):
    """Return the one bounded snapshot whose length and SHA-256 are pinned.

    A later read of the same path is a different object: a producer that
    replaces the artifact after verification would otherwise reach the packet
    parser, the trace comparison or the report while it claimed the pinned
    bytes. These bytes are what the caller consumes.
    """
    return _pinned_snapshot(root, rel, index, 'corpus artifact')[1]


def pinned_index(root, pin):
    """Parse the transfer index from the one snapshot whose SHA-256 is checked.

    Checking the pin with a separate read and then loading the index again
    leaves the same window: the parsed records need not be the hashed bytes.
    """
    if not isinstance(pin, str) or len(pin) != 64 or pin.strip('0123456789abcdef'):
        raise ValueError('invalid transfer index pin')
    try:
        data = _read_snapshot(root, 'TRANSFER_SHA256.tsv', MAX_INDEX_BYTES)
    except (OSError, ValueError):
        raise ValueError('transfer index unreadable') from None
    if hashlib.sha256(data).hexdigest() != pin:
        raise ValueError('transfer index pin mismatch')
    return parse_transfer_index(data)


def staged_name(name):
    """A staged entry is a filename inside the staging directory, not a path."""
    if (not isinstance(name, str) or not name or name in ('.', '..') or
            Path(name).name != name):
        raise ValueError('invalid staged input name')
    return name


def _staging_total(sizes, maximum):
    total = 0
    for size in sizes:
        if type(size) is not int or size < 0:
            raise ValueError('invalid staged input size')
        total += size
        if total > maximum:
            raise ValueError('input staging exceeds the scratch byte budget')
    return total


def staging_budget(sizes, *, packets=()):
    """Keep the original input limit even when there are no packet copies."""
    inputs = _staging_total(sizes, MAX_INPUT_STAGING_BYTES)
    references = _staging_total(packets, MAX_PACKET_STAGING_BYTES)
    return _staging_total((inputs, references), MAX_STAGING_BYTES)


def available_bytes(path):
    """Free bytes on the filesystem that would hold a new staging directory."""
    path = Path(path)
    while not path.exists() and path != path.parent:
        path = path.parent
    return shutil.disk_usage(path).free


def staging_directory(destination, sizes=(), *, packets=()):
    """Create the staging directory this run owns, refusing an existing path.

    Admission happens before anything is created, so a sequence that cannot fit
    the scratch budget or the free space refuses before a child is launched.
    """
    if destination.exists():
        raise ValueError('input staging directory already exists')
    if staging_budget(sizes, packets=packets) > available_bytes(destination.parent):
        raise ValueError('insufficient free space for input staging')
    try: destination.mkdir(parents=True)
    except FileExistsError: raise ValueError('input staging directory already exists') from None
    return destination


def release_staging(destination):
    """Drop one session's staged inputs once the child has consumed them."""
    try:
        shutil.rmtree(destination)
    except FileNotFoundError:
        pass


def stage_file(destination, number, name, data):
    """Write one verified byte string so the child can open it by path."""
    staged_name(name)
    directory = destination/('%04d' % number); directory.mkdir()
    path = directory/name
    with path.open('xb') as stream: stream.write(data)
    return str(path)


def stage_bytes(destination, entries):
    """Stage verified byte strings one at a time, releasing each snapshot."""
    entries = list(entries)
    for name, _ in entries:
        staged_name(name)
    staging_directory(destination, [len(data) for _, data in entries])
    return [stage_file(destination, number, name, data)
            for number, (name, data) in enumerate(entries)]


def read_owned(path, size, digest):
    """Read a staged copy this run owns and require the pinned length/digest."""
    with path.open('rb') as stream:
        data = read_bounded(stream, size, exact=size)
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError('staged snapshot differs from its pin')
    return data


def trace_contract(trace, count):
    # JSON booleans and floats compare equal to integers in Python; neither
    # is an actual frame index. Validate shape and exact types before equality.
    if (type(count) is not int or count < 0 or not isinstance(trace, list) or
        len(trace) != count or any(
            not isinstance(frame, dict) or
            type(frame.get('frame_index')) is not int or
            frame['frame_index'] != index
            for index, frame in enumerate(trace))):
        raise ValueError('trace count/order mismatch')


def validate_manifest(manifest, profile, kind, count):
    # A JSON schema version and dimensions are integers, not merely values
    # that compare equal to them (True == 1 and 1920.0 == 1920 in Python).
    if not isinstance(manifest, dict):
        raise ValueError('stale or incompatible manifest')
    geometry = manifest.get('geometry')
    if (type(manifest.get('schema_version')) is not int or
        manifest['schema_version'] != 1 or manifest.get('profile') != profile or
        manifest.get('kind') != kind or not isinstance(geometry, list) or
        len(geometry) != 2 or any(type(value) is not int for value in geometry) or
        geometry != [1920,1080] or
        manifest.get('timebase') != 'SDK default 30 fps' or
        manifest.get('sdk') != {'implementation':'original CFHD_EncodeSample','frozen_ref':FROZEN}):
        raise ValueError('stale or incompatible manifest')
    trace_contract(manifest.get('frames'), count)


def measure(root, index, encoder, work, profile, kind, count):
    manifest = json.loads(verified_bytes(root,profile+'/'+kind+'/manifest.json',index))
    validate_manifest(manifest,profile,kind,count)
    frames = manifest['frames']
    sdk_trace=verified_bytes(root,profile+'/'+kind+'/packets/trace.tsv',index).decode('utf-8').splitlines()
    expected_trace=['%d\t%d\tframe_%d.cfhd' % (f['frame_index'],f['sdk_byte_length'],f['frame_index']) for f in frames]
    if sdk_trace!=expected_trace: raise ValueError('original SDK trace count/order/size mismatch')
    for f in frames:
        if (index.get(f['input'])!=(f['input_byte_length'],f['input_sha256']) or
            index.get(f['packet'])!=(f['sdk_byte_length'],f['sdk_sha256'])):
            raise ValueError('frame/transfer provenance mismatch')
    # The child receives staged copies of the verified inputs, not corpus paths.
    declared = [index[f['input']][0] for f in frames]
    reference_sizes = [index[f['packet']][0] for f in frames]
    staging = staging_directory(work/'staged'/profile/kind, declared, packets=reference_sizes)
    try:
        inputs=[];packets=[]
        for number,f in enumerate(frames):
            source=verified_bytes(root,f['input'],index)
            packet=verified_bytes(root,f['packet'],index)
            q,s,t,masks=packet_tables(packet)
            if (q,s,t,masks)!=(f['packet_quant'],f['packet_scale'],f['packet_tags'],f['metadata_mask_ranges']):
                raise ValueError('packet tables/tags differ from manifest')
            inputs.append(stage_file(staging,2*number,Path(f['input']).name,source))
            packets.append(stage_file(staging,2*number+1,Path(f['packet']).name,packet))
        directory=work/profile/kind
        # A fresh directory is mandatory; stale emitted packets cannot fill gaps.
        if directory.exists(): raise ValueError('work output already exists')
        # The CLI owns and publishes only its final fresh output directory; the
        # validator owns the per-profile parent inside its unique run.
        directory.parent.mkdir(parents=True, exist_ok=True)
        prefix=[sys.executable,str(encoder)] if encoder.suffix=='.py' else [str(encoder)]
        subprocess.run(prefix+['--coefficient-hash','off','--quality',profile,str(directory)]+inputs,
                       check=True,capture_output=True,text=True)
        return _compare_frames(directory,frames,packets,profile,count)
    finally:
        release_staging(staging)


def output_bytes(path, maximum=MAX_PACKET_BYTES):
    """Read one nonempty encoder artifact under the trace or packet ceiling."""
    path = Path(path).absolute()
    # Keep both the child-created directory and its leaf relative to the
    # caller-owned parent, using the existing bounded regular-file reader.
    try:
        anchor = path.parent.parent.resolve(strict=True)
    except (OSError, RuntimeError):
        raise ValueError('missing or unsafe encoder output parent') from None
    data = _read_snapshot(anchor, path.parent.name + '/' + path.name, maximum)
    if not data:
        raise ValueError('empty encoder output')
    return data


def _compare_frames(directory,frames,packets,profile,count):
    trace = json.loads(output_bytes(directory/'trace.json', MAX_METADATA_BYTES))['frames']
    trace_contract(trace, count)
    rows=[]
    for f,actual,packet_path in zip(frames,trace,packets):
        idx = f['frame_index']
        ours = output_bytes(directory/('frame_%04d.cfhd' % idx), MAX_PACKET_BYTES)
        sdk=read_owned(Path(packet_path),f['sdk_byte_length'],f['sdk_sha256'])
        norm_sdk=sample.normalized_sample(sdk,sample.parse_sample(sdk),f['metadata_mask_ranges'])
        norm_ours=sample.normalized_sample(ours,sample.parse_sample(ours),f['metadata_mask_ranges'])
        q,s,t,m=packet_tables(ours)
        offsets=[] if norm_sdk==norm_ours else [i for i in range(min(len(norm_sdk),len(norm_ours))) if norm_sdk[i]!=norm_ours[i]]
        ranges=[]
        for offset in offsets:
            if ranges and ranges[-1][1]==offset: ranges[-1][1]=offset+1
            else: ranges.append([offset,offset+1])
        if len(norm_sdk)!=len(norm_ours): ranges.append([min(len(norm_sdk),len(norm_ours)),max(len(norm_sdk),len(norm_ours))])
        rows.append({'frame_index':idx,'sdk_bytes':len(sdk),'writer_bytes':len(ours),
            'equal':norm_sdk==norm_ours,'first_diff':first_diff(norm_sdk,norm_ours),
            'differing_byte_count':len(offsets)+abs(len(norm_sdk)-len(norm_ours)),
            'differing_offsets_first_32':offsets[:32],'differing_byte_ranges':ranges,
            'packet_tables_equal':q==f['packet_quant'] and s==f['packet_scale'],
            'previous_sample_bitrate':0 if idx==0 else frames[idx-1]['sdk_byte_length']*240,
            'sdk_quant':f['packet_quant'],'sdk_scale':f['packet_scale'],
            'sdk_tags':f['packet_tags']})
    # A hold witness needs prior entry, two consecutive actual in-band rates,
    # and stable changed packet tables, with scale tags unchanged. Low's base
    # and midpoint tables coincide: those tags cannot identify its hidden state
    # and therefore cannot yield a positive witness here.
    ceiling={'low':110000000,'medium':130000000,'high':150000000}.get(profile)
    witness=[];entered=False
    if ceiling:
        for i,row in enumerate(rows):
            bitrate=row['previous_sample_bitrate']
            if bitrate>ceiling: entered=True
            if bitrate<ceiling*8//10: entered=False
            row['in_hold_band']=ceiling*8//10<=bitrate<=ceiling
            row['noninitial_quant_tags']=row['sdk_quant']!=rows[0]['sdk_quant']
            if (profile!='low' and i and entered and row['in_hold_band'] and rows[i-1].get('in_hold_band') and
                row['noninitial_quant_tags'] and rows[i-1]['noninitial_quant_tags'] and
                row['sdk_quant']==rows[i-1]['sdk_quant'] and
                row['sdk_scale']==rows[i-1]['sdk_scale']==rows[0]['sdk_scale']):witness.append([i-1,i])
    return {'status':'PASS' if all(r['equal'] and r['packet_tables_equal'] for r in rows) else 'FAIL',
            'matched':sum(r['equal'] for r in rows),'requested':count,
            'hold_witness_pairs':witness,'frames':rows}


def reject_negative_ramp(out):
    """PASS means rejection of this fixed NON-QUALIFYING experiment, never admission."""
    if set(out) != {p+'/hold-ramp' for p in PROFILES[:3]}:
        raise ValueError('negative ramp coverage mismatch')
    for result in out.values():
        trace_contract(result['frames'], 40)
        if result['status'] != 'PASS':
            raise ValueError('negative ramp packet parity failed')
        if result['hold_witness_pairs'] or any(r['in_hold_band'] for r in result['frames']):
            raise ValueError('fixed negative ramp unexpectedly became a hold witness')
    return 'NON_QUALIFYING_NO_HOLD'


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--corpus',type=Path,required=True);p.add_argument('--index-sha256',required=True)
    p.add_argument('--encoder',type=Path,required=True);p.add_argument('--work',type=Path,required=True)
    p.add_argument('--report',type=Path,required=True);p.add_argument('--require-hold',action='store_true');p.add_argument('--sequences-only',action='store_true')
    p.add_argument('--expect-negative-ramp',action='store_true')
    a=p.parse_args();root=a.corpus.resolve()
    if a.expect_negative_ramp and (a.require_hold or a.sequences_only):
        p.error('negative ramp is separate from positive qualification')
    index=pinned_index(root,a.index_sha256)
    # Verify every indexed artifact, including manifests and original capture traces.
    for rel in index: verified(root,rel,index)
    inventory=json.loads(verified_bytes(root,'manifest.json',index))
    if (not isinstance(inventory, dict) or
        type(inventory.get('schema_version')) is not int or
        inventory['schema_version'] != 1 or inventory.get('profiles') != list(PROFILES)):
        raise ValueError('stale root manifest')
    capture=verified_bytes(root,'provenance/sdk_packet_capture.cpp',index)
    if inventory.get('capture_source_sha256')!=hashlib.sha256(capture).hexdigest():
        raise ValueError('capture source snapshot mismatch')
    expected_sources=['upstream/EncoderSDK/CFHDEncoder.cpp','upstream/EncoderSDK/SampleEncoder.cpp',
                      'upstream/Codec/encoder.c','upstream/Codec/quantize.c','upstream/Codec/config.h']
    frozen=inventory.get('frozen_source_sha256',{})
    if not isinstance(frozen, dict) or set(frozen)!=set(expected_sources):
        raise ValueError('missing frozen SDK provenance')
    for rel,digest in frozen.items():
        if sha_file(Path(__file__).resolve().parents[1]/rel)!=digest:
            raise ValueError('frozen SDK source hash mismatch: '+rel)
    a.work.mkdir(parents=True,exist_ok=True)
    run=Path(tempfile.mkdtemp(prefix='run-',dir=str(a.work)))
    out={}
    for profile in PROFILES:
        for kind,count in [('sequence-120f',120),('hold-ramp',40)]:
            if kind=='hold-ramp' and (profile=='filmscan1' or a.sequences_only):continue
            if a.expect_negative_ramp and kind!='hold-ramp':continue
            out[profile+'/'+kind]=measure(root,index,a.encoder.resolve(),run,profile,kind,count)
            print(profile+'/'+kind+' '+out[profile+'/'+kind]['status']+' '+str(out[profile+'/'+kind]['matched'])+'/'+str(count),flush=True)
    a.report.parent.mkdir(parents=True,exist_ok=True);a.report.write_text(json.dumps(out,indent=1)+'\n')
    if a.expect_negative_ramp:
        print('Expected rejection:',reject_negative_ramp(out))
        return 0
    failed=any(r['status']!='PASS' for r in out.values())
    missing_hold=[p for p in PROFILES[:3] if not out.get(p+'/hold-ramp',{}).get('hold_witness_pairs')]
    print(json.dumps({k:{x:v[x] for x in ('status','matched','requested','hold_witness_pairs')} for k,v in out.items()}))
    if a.require_hold and missing_hold: print('FAIL: no real packet hold witness for '+','.join(missing_hold));failed=True
    return int(failed)

if __name__=='__main__': raise SystemExit(main())
