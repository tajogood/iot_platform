import unittest
from gateway.registers import decode, width
from contracts import EdgeInput


class RegisterTests(unittest.TestCase):
    def test_orders(self):
        for order,words in [("big",[0x1234,0x5678]),("byte",[0x3412,0x7856]),
                            ("word",[0x5678,0x1234]),("little",[0x7856,0x3412])]:
            self.assertEqual(decode(words,"uint32",order),0x12345678)
        self.assertEqual(decode([0x0080],"int16","byte"),-32768)
        self.assertEqual(decode([65535],"int16","big"),-1)
        self.assertEqual(decode([0xffff,0xfffe],"int32","big"),-2)
        self.assertEqual(decode([0,0xbcc1],"float32","little"),-23.5)

    def test_invalid_frames(self):
        for words in [[0x7fc0,0],[0x7f80,0],[1],[1,2,3],[1,-1],[65536,0],[1,True]]:
            with self.assertRaises(ValueError):
                decode(words,"float32","big")

    def test_boundary(self):
        self.assertEqual(width("int32","word",65534),2)
        for bad in [dict(channel=65535,data_type="int32"),dict(byte_order="word"),dict(data_type="int64")]:
            with self.assertRaises(ValueError):
                EdgeInput(driver="rtu",**bad)
        with self.assertRaises(ValueError):
            EdgeInput(driver="mqtt",data_type="int16")
