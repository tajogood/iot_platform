import os

from pymodbus.client import ModbusTcpClient
from pymodbus.exceptions import ModbusException

from gateway.outbox import utc
from transport import POINT, CONTACT, ENERGY


def read_only(sending, data):
    if sending and len(data)==12 and data[7]==2 and data[8:10] in (b"\0\1",b"\0\2",b"\0\3") and data[10:]==b"\0\1":
        return data
    if (sending and len(data)==12 and data[7]==4 and data[10:]==bytes([0,1])
            and 10 <= int.from_bytes(data[8:10],"big") <= 1009):
        return data
    if sending and (len(data) != 12 or (data[7], data[8:]) not in {(2, b"\0\0\0\1"), (4, b"\0\0\0\1"), (4, b"\0\1\0\2")}):
        raise ValueError("모의 장비 읽기 범위를 벗어난 요청")
    return data


def client():
    return ModbusTcpClient(os.getenv("MODBUS_HOST", "meter"), port=15020,
                           timeout=0.6, retries=0, trace_packet=read_only)


def sample(meter, point=POINT):
    ts = utc()
    value = None
    try:
        if point == POINT:
            reply = meter.read_input_registers(0, count=1, device_id=1)
            if not reply.isError() and len(reply.registers) == 1:
                value = reply.registers[0] / 100
        elif point == ENERGY:
            reply = meter.read_input_registers(1, count=2, device_id=1)
            if not reply.isError() and len(reply.registers) == 2:
                high, low = reply.registers
                value = (high * 65536 + low) / 1000
        elif point == CONTACT:
            reply = meter.read_discrete_inputs(0, count=1, device_id=1)
            if not reply.isError() and reply.bits:
                value = int(reply.bits[0])
        else:
            raise ValueError("알 수 없는 모의 장치")
    except (OSError, ModbusException):
        meter.close()
    return dict(point_id=point, ts=ts, value=value,
                quality="comm_error" if value is None else "good")
