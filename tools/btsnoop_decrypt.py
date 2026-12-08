"""Decode a btsnoop_hci.log: print ATT writes/notifications, AES-decrypting 16 byte blocks.

Usage: python3 tools/btsnoop_decrypt.py bt_snoop/raw/<capture>.log  (written for issue #62)
"""
import struct, sys
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
KEY=bytes([0x34,0x52,0x2A,0x5B,0x7A,0x6E,0x49,0x2C,0x08,0x09,0x0A,0x9D,0x8D,0x2A,0x23,0xF8])
def dec(b):
    d=Cipher(algorithms.AES(KEY),modes.ECB()).decryptor(); return d.update(b)+d.finalize()
data=open(sys.argv[1],'rb').read()
off=16; n=0
while off+24<=len(data):
    olen,ilen,flags,drops,ts=struct.unpack('>IIIIq',data[off:off+24]); off+=24
    pkt=data[off:off+ilen]; off+=ilen; n+=1
    t=(ts-0x00dcddb30f2f8000)/1e6
    direction='TX' if not (flags&1) else 'RX'
    typ=pkt[0]
    if typ==2:  # ACL
        l2=pkt[5:]
        if len(l2)<4: continue
        cid=struct.unpack('<H',l2[2:4])[0]; att=l2[4:]
        if cid!=4 or not att: print(n,direction,'l2cap cid',cid,l2.hex()); continue
        op=att[0]
        if op in (0x52,0x12,0x1b,0x1d) and len(att)>=3:
            h=struct.unpack('<H',att[1:3])[0]; v=att[3:]
            s=f"{n:3} {t:.3f} {direction} op={op:02x} h=0x{h:04x} len={len(v)} {v.hex(' ')}"
            if len(v)%16==0 and len(v)>0:
                s+="\n      DEC "+dec(v).hex(' ')
            print(s)
        else:
            print(f"{n:3} {t:.3f} {direction} att op={op:02x} {att.hex(' ')}")
    else:
        print(n,direction,'hci type',typ,pkt[:12].hex(' '))
