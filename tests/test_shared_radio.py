"""Exercise H4 arbitration without pairing or modifying a Bluetooth device."""

import sys
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "player"))
from shared_radio import SharedRadio, completion, share


class Sink(list):
    def on_packet(self, data):
        self.append(data)


class RadioTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.controller, self.private, self.windows = Sink(), Sink(), Sink()
        self.radio = SharedRadio(self.controller, self.private, 0x33, b"target", 2)
        self.radio.usb = self.windows
        self.radio.attached = True

    def test_reset_and_reserved_link_are_local(self):
        self.radio.windows_command(bytes.fromhex("01 03 0c 00"))
        self.radio.windows_command(bytes.fromhex("01 05 04 0d") + b"target" + bytes(7))
        self.radio.windows_command(bytes.fromhex("01 06 04 03 33 00 13"))
        self.assertEqual(
            self.windows,
            [
                completion(0x0C03),
                bytes.fromhex("04 0f 04 0b 01 05 04"),
                bytes.fromhex("04 0f 04 02 01 06 04"),
            ],
        )
        self.assertFalse(self.controller)

    def test_split_credits_never_double_count(self):
        self.radio.on_packet(bytes.fromhex("04 13 09 02 34 00 01 00 33 00 03 00"))
        self.assertEqual(self.private, [bytes.fromhex("04 13 05 01 33 00 03 00")])
        self.assertEqual(self.windows, [bytes.fromhex("04 13 05 01 34 00 01 00")])

    def test_serialize_commands_and_partition_buffer_reply(self):
        read_size = bytes.fromhex("01 05 10 00")
        disconnect = bytes.fromhex("01 06 04 03 33 00 13")
        self.radio.windows_command(read_size)
        self.radio.send(disconnect)
        self.assertEqual(self.controller, [read_size])
        self.radio.on_packet(bytes.fromhex("04 0e 0b 01 05 10 00 fd 03 00 08 00 00 00"))
        self.assertEqual(self.controller, [read_size, disconnect])
        self.assertEqual(
            self.windows, [bytes.fromhex("04 0e 0b 01 05 10 00 fd 03 00 02 00 00 00")]
        )
        status = bytes.fromhex("04 0f 04 00 01 06 04")
        self.radio.on_packet(status)
        self.assertEqual(self.private, [status])

    def test_acl_ownership_and_disconnect(self):
        a = bytes.fromhex("02 33 20 01 00 77")
        b = bytes.fromhex("02 34 20 01 00 33")
        self.radio.windows_command(a)
        self.radio.windows_command(b)
        self.assertFalse(self.controller)
        linked = bytes.fromhex("04 03 0b 00 34 00") + b"second\x01\x00"
        self.radio.on_packet(linked)
        self.radio.windows_command(b)
        self.assertTrue(self.radio.traffic.is_set())
        self.radio.on_packet(a)
        self.radio.on_packet(b)
        lost = bytes.fromhex("04 05 04 00 34 00 13")
        self.radio.on_packet(lost)
        self.radio.windows_command(b)
        self.assertEqual(self.controller, [b])
        self.assertEqual(self.windows, [linked, b, lost])
        self.assertEqual(self.private, [a])

    def test_pairing_events_are_private(self):
        request = bytes.fromhex("04 17 06") + b"target"
        change = bytes.fromhex("04 08 04 00 33 00 01")
        self.radio.on_packet(request)
        self.radio.on_packet(change)
        self.assertEqual(self.private, [request, change])
        self.assertFalse(self.windows)

    def test_voice_commands_never_target_private_or_unknown_links(self):
        self.windows.voice_available = True
        for op in [0x07, 0x28, 0x3D]:
            self.radio.windows_command(bytes([1, op, 4, 2, 0x33, 0]))
        self.radio.windows_command(bytes.fromhex("01 29 04 06") + b"target")
        self.assertFalse(self.controller)
        self.assertEqual([p[3] for p in self.windows], [2] * 4)
        self.radio.windows_links.add(0x34)
        request = bytes.fromhex("01 28 04 02 34 00")
        self.windows.voice_available = False
        self.radio.windows_command(request)
        self.assertEqual(self.windows[-1][3], 0x11)
        self.windows.voice_available = True
        self.radio.windows_command(request)
        self.assertEqual(self.controller, [request])

    def test_synchronous_handles_do_not_become_acl_handles(self):
        for addr in (b"target", b"second"):
            event = bytes.fromhex("04 2c 11 00 35 00") + addr + bytes(8)
            self.radio.on_packet(event)
        self.assertEqual(len(self.windows), 1)
        self.assertEqual(len(self.private), 1)
        self.assertFalse(self.radio.windows_links)

    async def test_restore_event_mask_before_windows_initialization(self):
        host = MagicMock(pending_command=None)
        host.acl_packet_queue.max_in_flight = 8
        host.send_sync_command = AsyncMock()
        conn = SimpleNamespace(
            device=SimpleNamespace(host=host), handle=51, peer_address=b"target"
        )
        transport = MagicMock()

        @asynccontextmanager
        async def mounted(device):
            host.send_sync_command.assert_awaited_once()
            mask = host.send_sync_command.await_args.args[0]
            self.assertEqual(mask.event_mask_page_2, bytes(8))
            radio = transport.source.set_packet_sink.call_args.args[0]
            device.send(bytes.fromhex("01 1a 0c 01 03"))
            radio.on_packet(completion(0x0C1A))
            radio.traffic.set()
            yield object()

        with (
            patch("shared_radio.attach", mounted),
            patch("shared_radio.BluetoothDevice.enable_voice", return_value=False),
            patch(
                "shared_radio.BluetoothDevice.close_voice", new_callable=AsyncMock
            ) as close,
        ):
            async with share(transport, conn) as (radio, _):
                self.assertTrue(radio.ready.is_set())
                self.assertEqual(host.acl_packet_queue.max_in_flight, 6)
        self.assertFalse(radio.attached)
        close.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
