"""Modbus input words in ascending address order, before engineering scaling."""
import math
import struct
from typing import Literal

DataType = Literal["uint16", "int16", "uint32", "int32", "float32"]
ByteOrder = Literal["big", "byte", "word", "little"]
FORMATS = {"uint16": ">H", "int16": ">h", "uint32": ">I", "int32": ">i", "float32": ">f"}


def width(kind, order, address):
    if kind not in FORMATS or order not in ("big", "byte", "word", "little"):
        raise ValueError("지원하지 않는 Modbus 형식입니다")
    count = struct.calcsize(FORMATS[kind]) // 2
    if count == 1 and order not in ("big", "byte"):
        raise ValueError("16비트 순서는 AB 또는 BA입니다")
    if not 0 <= address <= 65536 - count:
        raise ValueError("레지스터 주소 범위를 초과합니다")
    return count


def decode(words, kind, order):
    if len(words) != width(kind, order, 0):
        raise ValueError("레지스터 개수가 일치하지 않습니다")
    parts = []
    for word in words:
        if type(word) is not int or not 0 <= word <= 65535:
            raise ValueError("레지스터 원본은 0~65535 정수입니다")
        parts.append(word.to_bytes(2, "little" if order in ("byte", "little") else "big"))
    if order in ("word", "little"):
        parts.reverse()
    value = struct.unpack(FORMATS[kind], b"".join(parts))[0]
    if not math.isfinite(value):
        raise ValueError("유효한 실수가 아닙니다")
    return value


def extended(spec):
    return spec.get("data_type", "uint16") != "uint16" or spec.get("byte_order", "big") != "big"
