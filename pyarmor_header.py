import ctypes as c
class PyArmorHeader(c.LittleEndianStructure):
    _pack_ = 1

    _fields_ = [
        ("magic",    c.c_char * 8),
        ("reserved0", c.c_uint8),
        ("major",    c.c_uint8),
        ("minor",    c.c_uint8),
        ("reserved1", c.c_uint8),
        ("pyc_magic",     c.c_uint8 * 4),
        ("header_check", c.c_uint8 * 2),
        ("reserved2", c.c_uint8 * 2),
        ("protection_type", c.c_uint32),
        ("unknown_0x18", c.c_uint32),
        ("blob_offset", c.c_uint32),
        ("blob_size", c.c_uint32),
    ]