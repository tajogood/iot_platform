"""Virtual power register and leak contact on a shared remote I/O device."""
import os
import time

from pymodbus.datastore import ModbusDeviceContext, ModbusServerContext
from pymodbus.server import StartTcpServer


def power(slot):
    return 400 + (slot * 17 % 83)


class Meter(ModbusDeviceContext):
    def getValues(self, func_code, address, count=1):
        if func_code == 4 and 10 <= address <= 1009 and count == 1:
            return [[235, 55, 650, 420, 18, 45][(address-10) % 6]]
        if (func_code,address,count)==(2,3,1):
            return [bool(int(time.time()//15)%2)]
        if func_code==2 and address in (1,2) and count==1:
            return [os.getenv("DEMO_FIRE_STATE") == {1:"fire",2:"fault"}[address]]
        if (func_code, address, count) == (2, 0, 1):
            return [bool(int(time.time() // 6) % 2)]
        if (func_code, address, count) == (4, 0, 1):
            return [power(int(time.time() // 3))]
        if (func_code, address, count) == (4, 1, 2):
            # Deterministic synthetic Wh counter with a separate base load.
            wh = 500000 + 72 * (int(time.time() // 60) - 28000000)
            return [wh >> 16, wh & 65535]
        return super().getValues(func_code, address, count)


if __name__ == "__main__":
    StartTcpServer(context=ModbusServerContext(devices={1: Meter()}, single=False),
                   address=(os.getenv("BIND", "127.0.0.1"), 15020))
