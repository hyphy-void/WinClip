"""Synthetic calls with a mock libusb backend. No device access or recording."""

import asyncio
import struct
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import usb1

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "player"))
from usb_bluetooth import ACL_OUT, BluetoothDevice
from usb_voice import SCO_IN, SCO_OUT
from usbip_server import ISO, REPLY, Stall, _Transfer

LINK = bytes.fromhex("04 2c 11 00 35 00") + b"second\x02" + bytes(7)
DISCONNECT = bytes.fromhex("04 05 04 00 35 00 13")
SELECT = struct.pack("<BBHHH", 1, 11, 2, 1, 0)


class NativeTransfer:
    def __init__(self, handle, count):
        self.handle = handle
        self.count = count
        self.cancelled = False
        self.doomed = False

    def setIsochronous(
        self, ep, buffer, *, callback, timeout, iso_transfer_length_list
    ):
        self.ep = ep
        self.buffer = buffer
        self.lengths = tuple(iso_transfer_length_list)
        self.callback = callback

    def submit(self):
        self.handle.append(self)

    def finish(self, packets=(), status=usb1.TRANSFER_COMPLETED):
        self.status = status
        self.packets = packets
        self.callback(self)

    def cancel(self):
        if self.doomed:
            raise usb1.USBErrorNotFound()
        self.cancelled = True
        self.finish(status=usb1.TRANSFER_CANCELLED)

    def doom(self):
        self.doomed = True

    def getStatus(self):
        return self.status

    def iterISO(self):
        return iter(self.packets)


def mock_transport(submissions, interval=1, speed=usb1.SPEED_FULL):
    handle = MagicMock()
    handle.getTransfer.side_effect = lambda iso_packets: NativeTransfer(
        submissions, iso_packets
    )
    handle.getConfiguration.return_value = 1
    dev = handle.getDevice.return_value
    dev.getDeviceSpeed.return_value = speed
    config = MagicMock()
    config.getConfigurationValue.return_value = 1
    setting = MagicMock()
    setting.getNumber.return_value = 1
    setting.getClassTuple.return_value = (224, 1)
    setting.getProtocol.return_value = 1
    setting.getAlternateSetting.return_value = 4
    endpoints = []
    for address in [0x85, 5]:
        endpoint = MagicMock()
        endpoint.getAddress.return_value = address
        endpoint.getInterval.return_value = interval
        endpoint.getMaxPacketSize.return_value = 17
        endpoint.getAttributes.return_value = 1
        endpoints.append(endpoint)
    setting.__iter__.return_value = endpoints
    config.__iter__.return_value = [[setting]]
    dev.iterConfigurations.return_value = [config]
    return SimpleNamespace(device=handle, sco_interface=None)


class VoiceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.sent = []
        self.usb = BluetoothDevice(self.sent.append)
        self.ops = []
        self.transport = mock_transport(self.ops)
        self.handle = self.transport.device
        self.addAsyncCleanup(self.usb.close_voice)

    async def start(self):
        self.assertTrue(self.usb.enable_voice(self.transport))
        self.handle.claimInterface.assert_called_once_with(1)
        await self.usb.control(SELECT, b"")
        self.usb.on_packet(LINK)

    async def test_voice_needs_successful_link_and_active_alternate(self):
        self.assertTrue(self.usb.enable_voice(self.transport))
        await self.usb.control(SELECT, b"")
        for packet in [
            LINK[:3] + b"\1" + LINK[4:],
            bytes.fromhex("04 03 0b 00 33 00") + b"second\x01\x00",
        ]:
            self.usb.on_packet(packet)
            with self.assertRaises(Stall):
                await self.usb.transfer(SCO_IN, 17, b"", (17,))
        self.usb.on_packet(LINK)
        with self.assertRaises(Stall):
            await self.usb.transfer(SCO_IN, 18, b"", (18,))
        await self.usb.control(struct.pack("<BBHHH", 1, 11, 0, 1, 0), b"")
        with self.assertRaises(Stall):
            await self.usb.transfer(SCO_IN, 17, b"", (17,))
        self.handle.setInterfaceAltSetting.assert_not_called()
        self.assertFalse(self.ops)

    async def test_iso_read_short_and_lost_packets_keep_their_slots(self):
        await self.start()
        urb = _Transfer(
            8, True, 3, 51, 42, bytes(8), b"", [(0, 17), (17, 17), (34, 17)]
        )
        task = asyncio.create_task(urb.execute(self.usb))
        await asyncio.sleep(0)
        self.handle.setInterfaceAltSetting.assert_called_once_with(1, 4)
        (op,) = self.ops
        self.assertEqual((op.ep, op.buffer, op.count), (0x85, 51, 3))
        await asyncio.to_thread(op.finish, [(0, b"123"), (1, b"bad"), (0, b"45")])
        reply = await asyncio.wait_for(task, 1)
        self.assertEqual(REPLY.unpack_from(reply), (3, 8, 0, 5, 42, 3, 1))
        self.assertEqual(reply[48:53], b"12345")
        self.assertEqual(self.usb.voice.rx_bytes, 5)
        self.assertEqual(self.usb.voice.bad_slots, 1)
        self.assertEqual(
            list(ISO.iter_unpack(reply[53:])),
            [(0, 17, 3, 0), (17, 17, 0, -84), (34, 17, 2, 0)],
        )
        self.assertTrue(op.doomed)

    async def test_out_keeps_short_boundaries_and_waits_for_completion(self):
        await self.start()
        data = bytes(range(39))
        task = asyncio.create_task(self.usb.transfer(SCO_OUT, 39, data, (17, 5, 17)))
        await asyncio.sleep(0)
        a, b = self.ops
        self.assertEqual((a.ep, a.lengths, a.buffer), (5, (17, 5), data[:22]))
        self.assertEqual((b.ep, b.lengths, b.buffer), (5, (17,), data[22:]))
        a.finish([(0, data[:17]), (0, data[17:22])])
        await asyncio.sleep(0)
        self.assertFalse(task.done())
        b.finish([(0, data[22:])])
        self.assertEqual(await asyncio.wait_for(task, 1), b"")
        self.assertEqual(self.usb.voice.tx_bytes, 39)
        self.assertFalse(self.sent)

    async def test_unlink_and_disconnect_release_only_voice(self):
        await self.start()

        async def read():
            return await self.usb.transfer(SCO_IN, 17, b"", (17,))

        first = asyncio.create_task(read())
        second = asyncio.create_task(read())
        await asyncio.sleep(0)
        first.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await first
        self.usb.on_packet(DISCONNECT)
        with self.assertRaises(Stall):
            await asyncio.wait_for(second, 1)
        self.assertTrue(all(op.cancelled for op in self.ops))
        self.handle.setInterfaceAltSetting.assert_called_once_with(1, 4)
        self.assertFalse(self.usb.voice.pending)
        with self.assertRaises(Stall):
            await read()
        await self.usb.control(SELECT, b"")
        self.usb.on_packet(LINK)
        resumed = asyncio.create_task(read())
        await asyncio.sleep(0)
        self.ops[-1].finish([(0, b"resume")])
        self.assertEqual((await asyncio.wait_for(resumed, 1)).packets, (b"resume",))
        self.handle.setInterfaceAltSetting.assert_called_once_with(1, 4)
        await self.usb.close_voice()
        self.handle.releaseInterface.assert_called_once_with(1)
        self.handle.close.assert_not_called()

    async def test_short_native_write_is_not_acknowledged(self):
        await self.start()
        task = asyncio.create_task(self.usb.transfer(SCO_OUT, 17, bytes(17), (17,)))
        await asyncio.sleep(0)
        self.ops[0].finish([(0, bytes(16))])
        with self.assertLogs("usb_voice", "WARNING"), self.assertRaises(Stall):
            await asyncio.wait_for(task, 1)
        self.assertFalse(self.usb.voice_available)

    async def test_native_failure_disables_voice_only(self):
        await self.start()
        self.handle.getTransfer.side_effect = usb1.USBErrorNotSupported()
        with self.assertLogs("usb_voice", "WARNING"), self.assertRaises(Stall):
            await self.usb.transfer(SCO_IN, 17, b"", (17,))
        self.assertFalse(self.usb.voice_available)
        acl = bytes.fromhex("33 20 01 00 55")
        await self.usb.transfer(ACL_OUT, 5, acl, ())
        self.assertEqual(self.sent, [b"\2" + acl])
        self.handle.resetDevice.assert_not_called()

    async def test_voice_summary_only_once_while_cancelling(self):
        await self.start()
        task = asyncio.create_task(self.usb.transfer(SCO_IN, 17, b"", (17,)))
        await asyncio.sleep(0)
        with self.assertLogs("usb_voice", "INFO") as logs:
            self.usb.on_packet(DISCONNECT)
            await self.usb.voice.reset()
        self.assertEqual(len(logs.output), 1)
        self.assertIn("Voice stop alt=2", logs.output[0])
        with self.assertRaises(Stall):
            await task

    async def test_interface_selection_and_claim_failure(self):
        bad = mock_transport([], interval=1, speed=usb1.SPEED_HIGH)
        with self.assertLogs("usb_bluetooth", "WARNING"):
            self.assertFalse(self.usb.enable_voice(bad))
            bad.device.claimInterface.assert_not_called()
            self.handle.claimInterface.side_effect = usb1.USBErrorBusy()
            self.assertFalse(self.usb.enable_voice(self.transport))
        self.assertFalse(self.usb.voice_available)
        high = mock_transport([], interval=4, speed=usb1.SPEED_HIGH)
        self.assertTrue(self.usb.enable_voice(high))


if __name__ == "__main__":
    unittest.main()
