import ast
import hashlib
from pathlib import Path
import struct

import pefile
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from pyarmor_header import PyArmorHeader
from dis2py import to_pseudocode

import dis

ROOT = Path(__file__).resolve().parent
PYD = ROOT / "dist" / "pyarmor_runtime_000000" / "pyarmor_runtime.pyd"
DEMO = ROOT / "dist" / "demo.py"

def extract_blob(source: bytes) -> bytes:
    pos = source.rfind(b"__pyarmor__(")
    start = source.index(b"b'", pos)
    end = start + 2
    while True:
        if source[end] == 0x5C:  # backslash
            end += 2
            continue
        if source[end] == 0x27:  # quote
            break
        end += 1
    return ast.literal_eval(source[start:end + 1].decode("ascii"))

def read_va(pe, va, size):
    return pe.get_data(va, size)

def make_md5_key(pe):
    #rva are for the version Pyarmor 9.3.1 (trial)
    pyarmorvax = read_va(pe, 0x8202C, 0x14)
    rsa_public_key = read_va(pe, 0x82060 + 0x20, 0x8C) # hardcoding the value of dword_82050 & dword_82054, its not gud but im a bad dev :(
    pyarmor_license = read_va(pe, 0x82130, 0x47)
    obf = pe.get_data(0x86140, 0x10E) # idk what the f is that problably an nonce or smth random gen
    unxor_obf = bytes(b ^ 0xF1 for b in obf)
    md5_key = hashlib.md5(pyarmorvax + rsa_public_key + pyarmor_license + unxor_obf).digest()
    return md5_key

def aes_ctr_decrypt(key: bytes, iv12: bytes, data: bytes) -> bytes:
    decryptor = Cipher(
        algorithms.AES(key),
        modes.CTR(iv12 + b"\x00\x00\x00\x02"),
    ).decryptor()
    return decryptor.update(data) + decryptor.finalize()

def decrypt_code_bodies(marshal_stream: bytearray, key: bytes) -> None:
    #find and loop on all co_code object
    #all co_code object are surrounded by __pyarmor__enter__ so we just gonna "pattern scan" all the co_code in the file and retreive the struct
    metas = []
    needle = b"\x73\x14\x00\x00\x00"
    pos = 0

    while True:
        pos = marshal_stream.find(needle, pos)
        if pos < 0:
            break

        #get the random number after __pyarmor__enter
        meta_off = pos + 5
        meta = bytes(marshal_stream[meta_off:meta_off + 20])

        if meta[:8] == b"\x00" * 8:
            flags = meta[8]
            meta9 = meta[9]
            start = meta[11]
            size = struct.unpack_from("<I", meta, 12)[0]
            depth = struct.unpack_from("<I", meta, 16)[0]
            metas.append((pos, flags, meta9, start, size, depth))

        pos += 1


    code_objects = []
    for pos in range(len(marshal_stream) - 5):
        if marshal_stream[pos] == 0xF3:
            length = struct.unpack_from("<I", marshal_stream, pos + 1)[0]
            if length >= 32 and pos + 5 + length <= len(marshal_stream):
                code_objects.append((pos, length, pos + 5))

    for meta_pos, flags, meta9, start, size, depth in metas:
        need = start + size + (0 if (flags & 2) else 12)

        candidates = [
            c for c in code_objects
            if c[0] < meta_pos and c[1] >= need
        ]
        if not candidates:
            continue

        _, code_len, code_off = candidates[-1]
        code = bytes(marshal_stream[code_off:code_off + code_len])

        #get locate IV based on C_ENTER formula
        if flags & 2:
            iv_off = meta9
        else:
            iv_off = start + size + meta9

        iv = code[iv_off:iv_off + 12]
        ciphertext = code[start:start + size]
        plaintext_body = aes_ctr_decrypt(key, iv, ciphertext)

        marshal_stream[code_off + start:code_off + start + size] = plaintext_body

        print(
            f"meta@{meta_pos:#x} code@{code_off:#x} "
            f"flags={flags} start={start:#x} size={size:#x} "
            f"iv={iv.hex()} -> {plaintext_body[:12].hex()}"
        )

def main():
    pe = pefile.PE(data=PYD.read_bytes())
    pe.get_memory_mapped_image(ImageBase=0x0)
    blob = extract_blob(DEMO.read_bytes())
    pyarmor_header = PyArmorHeader.from_buffer_copy(blob) # cast the 

    md5_key = make_md5_key(pe)

    offset = pyarmor_header.blob_offset
    size = pyarmor_header.blob_size
    nonce = blob[0x24:0x28] + blob[0x2C:0x34]

    ciphertext = blob[offset:offset + size]
    main_object = aes_ctr_decrypt(md5_key, nonce, ciphertext)

    OUT_MAIN = ROOT / "decrypted_main.bin"
    OUT_MAIN.write_bytes(main_object)
    print("[*] Main Blob Decrypted, attacking co_code objects...")
    inner_offset = int.from_bytes(main_object[0:4], "little") + int.from_bytes(main_object[4:8], "little")
    inner_size = int.from_bytes(main_object[8:12], "little")
    marshal_stream = bytearray(main_object[inner_offset:inner_offset + inner_size])

    decrypt_code_bodies(marshal_stream, md5_key)
    OUT = ROOT / "decrypted_demo_bodies.bin"
    OUT_PSEUDOCODE = ROOT / "unpacked.py"
    OUT_PSEUDOCODE.write_text(to_pseudocode(marshal_stream))
    OUT.write_bytes(marshal_stream)

main()