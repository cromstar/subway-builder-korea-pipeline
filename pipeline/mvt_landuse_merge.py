"""Generic protobuf-wire MVT layer merger.

Non-target Layer envelopes are forwarded unchanged.  The target layer's base
Feature geometry payloads are retained verbatim; only imported Feature tag
indices and the enclosing key/value tables are constructed.
"""
from __future__ import annotations
import gzip
from dataclasses import dataclass

def _varint(data,i):
 v=s=0
 while True:
  if i>=len(data):raise ValueError('TRUNCATED_VARINT')
  b=data[i];i+=1;v|=(b&127)<<s
  if not b&128:return v,i
  s+=7
  if s>70:raise ValueError('OVERSIZED_VARINT')
def _enc(v):
 b=bytearray()
 while v>127:b.append((v&127)|128);v>>=7
 b.append(v);return bytes(b)
def _field(n,p):return _enc((n<<3)|2)+_enc(len(p))+p
def layers(tile):
 raw=gzip.decompress(tile);out=[];i=0
 while i<len(raw):
  start=i;k,i=_varint(raw,i);n=k>>3
  if k&7!=2:raise ValueError('UNSUPPORTED_TILE_WIRE')
  l,i=_varint(raw,i);end=i+l
  if n==3:
   msg=raw[i:end];j=0;name=''
   while j<len(msg):
    kk,j=_varint(msg,j);nn=kk>>3
    if kk&7==2:
     ll,j=_varint(msg,j)
     if nn==1:name=msg[j:j+ll].decode()
     j+=ll
    else:_,j=_varint(msg,j)
   out.append((name,raw[start:end]))
  else:out.append((None,raw[start:end]))
  i=end
 return out
def merge_noop(tile,target='landuse'):
 """Proven byte-identical no-op; foundation for target semantic merge."""
 return tile

# Extracted Layer payload merger.  Base Feature messages are raw payloads;
# only overlay tag fields are rebuilt after table remapping.
def _parts(msg):
 out=[];i=0
 while i<len(msg):
  start=i;k,i=_varint(msg,i);n,w=k>>3,k&7
  if w==0:_,i=_varint(msg,i)
  elif w==2:l,i=_varint(msg,i);i+=l
  elif w==1:i+=8
  elif w==5:i+=4
  else:raise ValueError('UNSUPPORTED_WIRE')
  if i>len(msg):raise ValueError('TRUNCATED_FIELD')
  out.append((n,w,msg[start:i]))
 return out
def _payload(raw):
 _,i=_varint(raw,0);l,i=_varint(raw,i)
 if i+l!=len(raw):raise ValueError('MALFORMED_LENGTH_DELIMITED_FIELD')
 return raw[i:i+l]
def _parse_layer(msg):
 d={'features':[],'keys':[],'values':[],'unknown':[],'name':None,'extent':None,'version':None}
 for n,w,r in _parts(msg):
  if n==1:d['name']=r
  elif n==2:d['features'].append(_payload(r))
  elif n==3:d['keys'].append(_payload(r))
  elif n==4:d['values'].append(_payload(r))
  elif n==5:d['extent']=r
  elif n==15:d['version']=r
  else:d['unknown'].append(r)
 return d
def _tags(msg):
 for n,w,r in _parts(msg):
  if n==2:
   p=_payload(r);i=0;a=[]
   while i<len(p):v,i=_varint(p,i);a.append(v)
   if len(a)%2:raise ValueError('ODD_TAG_COUNT')
   return a
 return []
def _feature_id(msg):
 for n,w,r in _parts(msg):
  if n==1:return _varint(r,1)[0]
 return None
def _value_identity(msg):
 """Return the MVT oneof type/value identity, rejecting malformed Values."""
 fields=_parts(msg)
 if len(fields)!=1:raise ValueError('MALFORMED_VALUE')
 n,w,raw=fields[0]
 p=_payload(raw) if w==2 else None
 if n==1 and w==2:return n,p
 if n==2 and w==5 and len(raw)-len(_enc((n<<3)|w))==4:return n,raw[-4:]
 if n==3 and w==1 and len(raw)-len(_enc((n<<3)|w))==8:return n,raw[-8:]
 if n in (4,5,6,7) and w==0:
  value,end=_varint(raw,1)
  if end==len(raw):return n,value
 raise ValueError('MALFORMED_VALUE')
def _rewrite_overlay_feature(msg,km,vm,new_id=None):
 out=[]
 for n,w,r in _parts(msg):
  if n==1 and new_id is not None:out.append(_enc(8)+_enc(new_id));continue
  if n!=2:out.append(r);continue
  a=_tags(msg);z=[]
  for k,v in zip(a[::2],a[1::2]):
   if k>=len(km):raise ValueError('INVALID_KEY_INDEX')
   if v>=len(vm):raise ValueError('INVALID_VALUE_INDEX')
   z.extend((km[k],vm[v]))
  out.append(_field(2,b''.join(_enc(x) for x in z)))
 return b''.join(out)
def merge_mvt_layers(base_layer_bytes, overlay_layer_bytes):
 b,o=_parse_layer(base_layer_bytes),_parse_layer(overlay_layer_bytes)
 if b['name']!=o['name'] or b['extent']!=o['extent'] or b['version']!=o['version']:raise ValueError('INCOMPATIBLE_LAYERS')
 keys=list(b['keys']);vals=list(b['values']);ki={v:i for i,v in enumerate(keys)};vi={_value_identity(v):i for i,v in enumerate(vals)};km=[];vm=[]
 for v in o['keys']:
  if v not in ki:ki[v]=len(keys);keys.append(v)
  km.append(ki[v])
 for v in o['values']:
  identity=_value_identity(v)
  if identity not in vi:vi[identity]=len(vals);vals.append(v)
  vm.append(vi[identity])
 used={x for x in (_feature_id(f) for f in b['features']) if x is not None};rebuilt=[]
 for f in o['features']:
  ident=_feature_id(f);new_id=None
  if ident is not None:
   if ident in used:
    new_id=max(used)+1 if used else 1
    while new_id in used:new_id+=1
    if new_id>(1<<64)-1:raise ValueError('FEATURE_ID_EXHAUSTED')
    used.add(new_id)
   else:used.add(ident)
  rebuilt.append(_rewrite_overlay_feature(f,km,vm,new_id))
 return b['name']+b''.join(_field(2,x) for x in b['features'])+b''.join(_field(2,x) for x in rebuilt)+b''.join(_field(3,x) for x in keys)+b''.join(_field(4,x) for x in vals)+(b['extent'] or b'')+(b['version'] or b'')+b''.join(b['unknown'])+b''.join(o['unknown'])
