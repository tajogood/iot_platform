from unittest.mock import Mock
from gateway.collect import sample, accept_ack


def test_read_only():
    meter = Mock(spec=["read_input_registers"])
    reply = meter.read_input_registers.return_value
    reply.isError.return_value = False
    reply.registers = [421]
    assert sample(meter)["value"] == 4.21
    meter.read_input_registers.assert_called_once_with(0, count=1, device_id=1)


def test_missing_is_not_zero():
    meter = Mock()
    meter.read_input_registers.side_effect = TimeoutError()
    r = sample(meter)
    assert r["value"] is None and r["quality"] == "comm_error"


def test_only_matching_ack():
    payload = b'{"schema_version":1,"message_id":"a"}'
    assert accept_ack(payload, "a")
    assert not accept_ack(payload, "b")
    assert not accept_ack(b'{"schema_version":1,"message_id":"a","command":1}', "a")
