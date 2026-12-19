#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Fail-closed original SDK sequence and hold-band packet gate (#46)."""
import argparse
import hashlib
import json
import os
import subprocess
import tempfile
import sys
from pathlib import Path
from p6_output_paths import Directory, bounded_chunks
from p6_writer_parity import (MAX_INPUT_BYTES, MAX_MANIFEST_BYTES, MAX_PACKET_BYTES,
                             MAX_TRACE_BYTES, MAX_TRANSFER_INDEX_BYTES,
                             load_transfer_index, parse_transfer_index,
                             require_pinned, sha_bytes, sha_file, first_diff)
from sdk_gap_corpus import PROFILES, FROZEN, packet_tables, sample

# Tool budget for the one pinned capture source, not a SDK format maximum.
MAX_SOURCE_BYTES = 4 * 1024 * 1024


def artifact_path(root, rel, index):
    if not isinstance(rel,str) or rel.startswith(('/',chr(92))) or '..' in Path(rel).parts or ':' in rel or chr(92) in rel:
        raise ValueError('unsafe corpus artifact path')
    path = root/rel
    if root.resolve() not in path.resolve().parents: raise ValueError('artifact escapes corpus')
    if rel not in index: raise ValueError('artifact absent from transfer index: '+rel)
    return path


def verified(root, rel, index):
    path = artifact_path(root, rel, index)
    size, digest = index[rel]
    require_pinned(path,size,digest,index,root,rel)
    return path


def _pin(index, rel, expected, maximum, label):
    size, digest = index[rel]
    if expected is not None and expected != (size, digest):
        raise ValueError(label + ' disagrees with the transfer index')
    if type(size) is not int or not 0 <= size <= maximum:
        raise ValueError('invalid pinned byte length for ' + label)
    return size, digest


def snapshot(root, rel, index, maximum, label, expected=None):
    """Interpret exactly the bytes of one bounded read, bound to their pin.

    The digest covers the same bytes the caller parses, so a replacement of the
    path after verification cannot change what this gate consumed.
    """
    path = artifact_path(root, rel, index)
    size, digest = _pin(index, rel, expected, maximum, label)
    with Directory.open(path.parent) as parent:
        data = parent.read(path.name, maximum, exact=size)
    if sha_bytes(data) != digest:
        raise ValueError(label + ' hash mismatch')
    return data


def stage(directory, name, root, rel, index, maximum, label, expected=None):
    """Copy the verified bytes into an exclusively owned file for the child."""
    path = artifact_path(root, rel, index)
    size, digest = _pin(index, rel, expected, maximum, label)
    with Directory.open(path.parent) as parent, parent.file(path.name) as source, \
            directory.file(name, create=True) as target:
        actual = hashlib.sha256()
        count = 0
        for block in bounded_chunks(source, size, exact=size):
            count += len(block)
            actual.update(block)
            target.write(block)
        target.flush()
        os.fsync(target.fileno())
    if count != size or actual.hexdigest() != digest:
        raise ValueError(label + ' hash mismatch')
    return directory.path/name


def staging_directory(base, name):
    """Create this run's exclusively owned input staging directory."""
    directory = base/name
    try: directory.mkdir(parents=True)
    except FileExistsError: raise ValueError('input staging already exists') from None
    return directory


def load_pinned_index(root, digest):
    """Parse exactly the bounded index bytes whose digest was pinned."""
    with Directory.open(root) as base:
        data = base.read('TRANSFER_SHA256.tsv', MAX_TRANSFER_INDEX_BYTES)
    if sha_bytes(data) != digest: raise ValueError('transfer index pin mismatch')
    return parse_transfer_index(data)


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
    base=profile+'/'+kind
    manifest = json.loads(snapshot(root,base+'/manifest.json',index,MAX_MANIFEST_BYTES,'manifest'))
    validate_manifest(manifest,profile,kind,count)
    frames = manifest['frames']; inputs=[]; packets=[]
    sdk_trace=snapshot(root,base+'/packets/trace.tsv',index,MAX_TRACE_BYTES,'trace').decode('utf-8').splitlines()
    expected_trace=['%d\t%d\tframe_%d.cfhd' % (f['frame_index'],f['sdk_byte_length'],f['frame_index']) for f in frames]
    if sdk_trace!=expected_trace: raise ValueError('original SDK trace count/order/size mismatch')
    directory=work/profile/kind
    # A fresh directory is mandatory; stale emitted packets cannot fill gaps.
    if directory.exists(): raise ValueError('work output already exists')
    # The CLI owns and publishes only its final fresh output directory; the
    # validator owns the per-profile parent and its input staging inside its
    # unique run. The child receives copies, never the verified corpus paths.
    directory.parent.mkdir(parents=True, exist_ok=True)
    staging=staging_directory(directory.parent,kind+'-inputs')
    with Directory.open(staging) as staged:
        for f in frames:
            packet=snapshot(root,f['packet'],index,MAX_PACKET_BYTES,'packet',
                            (f['sdk_byte_length'],f['sdk_sha256']))
            q,s,t,masks=packet_tables(packet)
            if (q,s,t,masks)!=(f['packet_quant'],f['packet_scale'],f['packet_tags'],f['metadata_mask_ranges']):
                raise ValueError('packet tables/tags differ from manifest')
            inputs.append(str(stage(staged,'input_%04d.bgra'%f['frame_index'],root,f['input'],index,
                                    MAX_INPUT_BYTES,'input',(f['input_byte_length'],f['input_sha256']))))
            packets.append(packet)
    prefix=[sys.executable,str(encoder)] if encoder.suffix=='.py' else [str(encoder)]
    subprocess.run(prefix+['--coefficient-hash','off','--quality',profile,str(directory)]+inputs,
                   check=True,capture_output=True,text=True)
    trace=json.loads((directory/'trace.json').read_text())['frames'];trace_contract(trace,count)
    rows=[]
    for f,actual,sdk in zip(frames,trace,packets):
        idx=f['frame_index']; ours=(directory/('frame_%04d.cfhd'%idx)).read_bytes()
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
    index=load_pinned_index(root,a.index_sha256)
    # Verify every indexed artifact, including manifests and original capture traces.
    for rel in index: verified(root,rel,index)
    inventory=json.loads(snapshot(root,'manifest.json',index,MAX_MANIFEST_BYTES,'root manifest'))
    if (not isinstance(inventory, dict) or
        type(inventory.get('schema_version')) is not int or
        inventory['schema_version'] != 1 or inventory.get('profiles') != list(PROFILES)):
        raise ValueError('stale root manifest')
    if inventory.get('capture_source_sha256')!=sha_bytes(
            snapshot(root,'provenance/sdk_packet_capture.cpp',index,MAX_SOURCE_BYTES,'capture source')):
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
