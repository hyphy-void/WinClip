"""Exercise H4 arbitration without pairing or modifying a Bluetooth device."""

import asyncio
import struct
import sys
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "player"))
import play
from shared_radio import SharedRadio, completion, share
from windows_media import WindowsMedia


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

    async def test_echo_wait_checks_connection_identifier_command_and_crc(self):
        manager = MagicMock()
        manager.next_identifier.return_value = 7
        conn = MagicMock()
        conn.device.l2cap_channel_manager = manager
        original = manager.on_l2cap_echo_response
        payload = play.tlv(9, play.PROFILE)
        valid = play.frame(5, 1, payload, 0xF3)

        def send(_, cid, req):
            for peer, ident, data in [
                (MagicMock(), 7, valid),
                (conn, 8, valid),
                (conn, 7, play.frame(5, 2, payload, 0xF3)),
                (conn, 7, valid[:-1] + bytes([valid[-1] ^ 1])),
            ]:
                manager.on_l2cap_echo_response(
                    peer, cid, SimpleNamespace(identifier=ident, data=data)
                )

        manager.send_control_frame.side_effect = send
        self.assertFalse(await play.exchange_echo(conn, 5, 1, payload, 0.01))
        self.assertIs(manager.on_l2cap_echo_response, original)
        manager.send_control_frame.side_effect = lambda peer, cid, req: (
            manager.on_l2cap_echo_response(
                peer, cid, SimpleNamespace(identifier=req.identifier, data=valid)
            )
        )
        async with asyncio.timeout(0.5):
            self.assertTrue(await play.exchange_echo(conn, 5, 1, payload, 3))
        self.assertIs(manager.on_l2cap_echo_response, original)

    async def test_missing_echo_restores_original_pacing_and_closes_failed_signaling(
        self,
    ):
        conn = MagicMock(handle=7)
        conn.device.connections = {7: conn}
        proto = MagicMock()
        proto.l2cap_channel.state = play.l2cap.ClassicChannel.State.OPEN
        proto.l2cap_channel.disconnect = AsyncMock()
        proto.discover_remote_endpoints = AsyncMock(return_value=[])
        with (
            patch.object(play.avdtp.Protocol, "connect", AsyncMock(return_value=proto)),
            patch.object(
                play,
                "exchange_echo",
                AsyncMock(side_effect=[True, False, False, False, False]),
            ) as echo,
            self.assertRaisesRegex(RuntimeError, "No L2HC"),
        ):
            await play.negotiate_media(conn, responsive=True)
        self.assertEqual(
            [(c.args[-1], c.kwargs["responsive"]) for c in echo.await_args_list],
            [(0.08, True), (0.1, True), (0.06, False), (0.3, False), (0.2, False)],
        )
        proto.l2cap_channel.disconnect.assert_awaited_once()

    async def test_shared_start_does_not_wait_for_unrelated_acl_traffic(self):
        host = MagicMock(pending_command=None)
        host.acl_packet_queue.max_in_flight = 8
        host.supports_command.return_value = False
        media = WindowsMedia(MagicMock(host=host), b"target")
        transport = MagicMock()

        @asynccontextmanager
        async def mounted(device):
            radio = transport.source.set_packet_sink.call_args.args[0]
            radio.ready.set()
            yield object()

        with (
            patch("shared_radio.attach", mounted),
            patch("shared_radio.BluetoothDevice.enable_voice", return_value=False),
            patch("shared_radio.BluetoothDevice.close_voice", new_callable=AsyncMock),
        ):
            async with (
                asyncio.timeout(1.5),
                share(transport, media=media) as (radio, _),
            ):
                self.assertFalse(radio.traffic.is_set())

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

    def test_media_host_leaves_advertising_mode_to_windows(self):
        from bumble import hci
        from windows_media import MediaHost

        host = MediaHost()
        host.local_supported_commands = (1 << 512) - 1
        self.assertFalse(
            host.supports_command(
                hci.HCI_LE_READ_NUMBER_OF_SUPPORTED_ADVERTISING_SETS_COMMAND
            )
        )
        self.assertFalse(
            host.supports_command(
                hci.HCI_LE_READ_MAXIMUM_ADVERTISING_DATA_LENGTH_COMMAND
            )
        )
        self.assertTrue(host.supports_command(hci.HCI_READ_BUFFER_SIZE_COMMAND))
        self.assertTrue(host.supports_command(hci.HCI_LE_READ_BUFFER_SIZE_COMMAND))

    def test_windows_advertising_and_headset_commands_share_the_queue(self):
        enable = bytes.fromhex("01 0a 20 01 01")
        read_rssi = bytes.fromhex("01 05 14 02 33 00")
        self.radio.windows_command(enable)
        self.radio.send(read_rssi)
        self.assertEqual(self.controller, [enable])
        self.radio.on_packet(completion(0x200A))
        self.assertEqual(self.controller, [enable, read_rssi])
        reply = bytes.fromhex("04 0e 07 01 05 14 00 33 00 c0")
        self.radio.on_packet(reply)
        self.assertEqual(self.windows, [completion(0x200A)])
        self.assertEqual(self.private, [reply])


class WindowsLinkTests(unittest.IsolatedAsyncioTestCase):
    def volume_link(self):
        self.secure()

        def acl(cid, data):
            return (
                struct.pack("<BHHHH", 2, 0x2033, len(data) + 4, len(data), cid) + data
            )

        self.radio.on_packet(acl(1, bytes.fromhex("02 02 04 00 17 00 34 02")))
        self.radio.windows_command(
            acl(1, bytes.fromhex("03 02 08 00 43 00 34 02 00 00 00 00"))
        )
        self.radio.windows_command(
            acl(
                564,
                bytes.fromhex("10 11 0e 03 48 00 00 19 58 31 00 00 05 0d 00 00 00 00"),
            )
        )
        self.radio.on_packet(
            acl(67, bytes.fromhex("12 11 0e 0f 48 00 00 19 58 31 00 00 02 0d 25"))
        )
        self.windows.clear()
        self.private.clear()
        return acl, self.link.volume

    def test_avrcp_volume_preserves_windows_notifications_and_credits(self):
        acl, volume = self.volume_link()
        conn = MagicMock()
        self.assertEqual(volume.poll(conn, None, False), 0x8025)
        self.assertIsNone(volume.poll(conn, 18, True))
        conn.send_l2cap_pdu.assert_not_called()
        self.assertIsNone(volume.poll(conn, None, False))
        conn.send_l2cap_pdu.assert_called_once_with(
            564, bytes.fromhex("f0 11 0e 00 48 00 00 19 58 50 00 00 01 12")
        )
        self.radio.on_packet(
            acl(67, bytes.fromhex("f2 11 0e 09 48 00 00 19 58 50 00 00 01 12"))
        )
        self.assertEqual(volume.poll(conn, None, False), 0x8212)
        self.assertFalse(self.windows or self.private)
        gesture = acl(67, bytes.fromhex("12 11 0e 0d 48 00 00 19 58 31 00 00 02 0d 1a"))
        self.radio.on_packet(gesture)
        self.assertEqual(self.windows, [gesture])
        self.assertEqual(volume.poll(conn, None, False), 0x811A)
        self.radio.on_packet(self.down)
        self.assertEqual(volume.poll(conn, 127, False), 0x8300)
        self.assertEqual(conn.send_l2cap_pdu.call_count, 1)

    def test_volume_recovers_only_from_a_matching_windows_notification(self):
        acl, volume = self.volume_link()
        conn = MagicMock()
        self.assertEqual(volume.poll(conn, None, False), 0x8025)
        volume.poll(conn, 18, False)
        with patch("avrcp_volume.time.monotonic", return_value=1e12):
            self.assertEqual(volume.poll(conn, None, False), 0x8300)
        change = bytes.fromhex("12 11 0e 0d 48 00 00 19 58 31 00 00 02 0d 1a")
        self.radio.on_packet(acl(67, b"\x22" + change[1:]))
        self.assertIsNone(volume.poll(conn, None, False))
        self.radio.on_packet(acl(67, change))
        # Reconcile as an initial reading, never as a volume-up gesture.
        self.assertEqual(volume.poll(conn, None, False), 0x801A)
        with patch("avrcp_volume.time.monotonic", return_value=1e12):
            volume.poll(conn, 15, False)
        self.assertNotEqual(volume.pending[0], 15)
        late = acl(67, bytes.fromhex("f2 11 0e 09 48 00 00 19 58 50 00 00 01 12"))
        self.radio.on_packet(late)
        self.assertIn(late, self.windows)
        self.assertIsNone(volume.poll(conn, None, False))
        self.assertIsNotNone(volume.pending)

    def test_avrcp_timeout_keeps_windows_in_control(self):
        acl, volume = self.volume_link()
        conn = MagicMock()
        volume.poll(conn, 18, False)
        with patch("avrcp_volume.time.monotonic", return_value=1e12):
            self.assertEqual(volume.poll(conn, 55, False), 0x8300)
        late = acl(67, bytes.fromhex("f2 11 0e 09 48 00 00 19 58 50 00 00 01 12"))
        self.radio.on_packet(late)
        self.assertEqual(self.windows, [late])
        self.assertIsNone(volume.poll(conn, 100, False))
        self.assertEqual(conn.send_l2cap_pdu.call_count, 1)

    def setUp(self):
        self.controller, self.private, self.windows = Sink(), Sink(), Sink()
        manager = SimpleNamespace(
            identifiers={},
            find_channel=lambda handle, cid: True if cid == 65535 else None,
        )
        self.device = SimpleNamespace(
            host=self.private, connections={}, l2cap_channel_manager=manager
        )
        self.link = WindowsMedia(self.device, b"target")
        self.radio = SharedRadio(
            self.controller, self.private, None, None, 2, self.link
        )
        self.radio.usb = self.windows
        self.radio.attached = True
        self.up = bytes.fromhex("04 03 0b 00 33 00") + b"target\x01\x00"
        self.down = bytes.fromhex("04 05 04 00 33 00 16")
        self.auth = bytes.fromhex("04 06 03 00 33 00")
        self.encrypt = bytes.fromhex("04 08 04 00 33 00 01")
        self.radio.on_packet(self.up)

    def secure(self):
        conn = SimpleNamespace(authenticated=True, encryption=False)
        self.device.connections[0x33] = conn
        self.radio.on_packet(self.auth)
        self.assertFalse(self.link.ready.is_set())
        conn.encryption = True
        self.radio.on_packet(self.encrypt)
        return conn

    async def test_windows_controls_security_and_disconnect(self):
        key_request = bytes.fromhex("04 17 06") + b"target"
        self.radio.on_packet(key_request)
        conn = self.secure()
        self.assertIs(await self.link.wait_connected(self.fail), conn)
        self.assertEqual(self.private, [self.up, self.auth, self.encrypt])
        self.assertEqual(self.windows, [self.up, key_request, self.auth, self.encrypt])
        disconnect = bytes.fromhex("01 06 04 03 33 00 13")
        self.radio.windows_command(disconnect)
        self.assertEqual(self.controller, [disconnect])
        self.radio.on_packet(self.down)
        self.assertFalse(self.link.ready.is_set())
        self.assertIsNone(self.link.handle)
        self.assertEqual(self.private[-1], self.down)
        self.assertEqual(self.windows[-1], self.down)

    async def test_encrypted_peer_reconnect_without_local_auth_event(self):
        # Use Bumble itself. A BR/EDR E0 Encryption Change doesn't set
        # Connection.authenticated when the local host didn't initiate auth.
        from bumble.device import Device
        from bumble.host import Host

        dev = Device(name="audio test", host=Host())
        dev.host.ready = True
        dev.host.acl_packet_queue = MagicMock()
        link = self.radio.media = WindowsMedia(dev, b"target")
        self.radio.on_packet(self.up)
        conn = dev.connections[51]
        self.radio.on_packet(self.encrypt)
        self.assertTrue(conn.encryption)
        self.assertFalse(conn.authenticated)
        self.assertFalse(link.ready.is_set())

        def reply(peer, status=0):
            self.radio.busy = (0x040B, True)
            event = bytes.fromhex("04 0e 0a 01 0b 04") + bytes([status]) + peer
            self.radio.on_packet(event)
            self.assertEqual(self.windows[-1], event)

        reply(b"second")
        reply(b"target", 1)
        self.assertFalse(link.ready.is_set())
        reply(b"target")
        self.assertTrue(link.ready.is_set())
        self.assertIs(await link.wait_connected(self.fail), conn)
        self.assertFalse(conn.authenticated)
        self.radio.on_packet(self.down)
        self.radio.on_packet(self.up)
        self.assertFalse(link.ready.is_set())
        reply(b"target")
        self.assertFalse(link.ready.is_set())
        self.radio.on_packet(self.encrypt)
        self.assertTrue(link.ready.is_set())
        self.radio.on_packet(self.encrypt[:-1] + b"\x00")
        self.assertFalse(link.ready.is_set())
        self.radio.on_packet(self.encrypt)
        self.assertTrue(link.ready.is_set())
        self.radio.on_packet(bytes.fromhex("04 06 03 05 33 00"))
        reply(b"target")
        self.assertFalse(link.ready.is_set())
        self.radio.on_packet(self.down)
        reply(b"target")
        self.radio.on_packet(self.up)
        self.radio.on_packet(self.encrypt)
        self.assertFalse(link.ready.is_set())

    async def test_disconnected_generation_cannot_start_on_a_reused_handle(self):
        import asyncio

        async def reconnect(_):
            self.radio.on_packet(self.down)
            self.radio.on_packet(self.up)
            self.secure()

        with (
            patch.object(asyncio, "sleep", reconnect),
            self.assertRaisesRegex(RuntimeError, "disconnected during START"),
        ):
            await self.link.wait_connected(self.fail)
        self.assertIs(
            await self.link.wait_connected(self.fail), self.device.connections[51]
        )

    def test_voice_tracks_only_this_headset_and_clears_on_teardown(self):
        def sync(address, status=0):
            self.radio.on_packet(
                bytes([4, 0x2C, 17, status, 0x45, 0]) + address + b"\x02" + bytes(7)
            )

        sync(b"second")
        sync(b"target", 1)
        self.assertFalse(self.link.voice_handles)
        sync(b"target")
        self.assertEqual(self.link.voice_handles, {0x45})
        self.radio.on_packet(bytes.fromhex("04 05 04 00 45 00 16"))
        self.assertFalse(self.link.voice_handles)
        self.assertEqual(self.link.handle, 0x33)
        sync(b"target")
        self.radio.on_packet(self.down)
        self.assertFalse(self.link.voice_handles)

    def test_windows_profiles_and_media_have_separate_channels(self):
        self.secure()
        self.windows.clear()
        self.private.clear()
        echo = bytes.fromhex("02 33 20 0a 00 06 00 01 00 08 03 02 00 3f 01")
        media = bytes.fromhex("02 33 20 05 00 03 00 ff ff 11")
        fragment = bytes.fromhex("02 33 10 02 00 00 11")
        config = bytes.fromhex("02 33 20 0c 00 08 00 01 00 04 01 04 00 ff ff 00 00")
        profile = bytes.fromhex("02 33 20 05 00 03 00 40 00 11")
        for packet in (echo, config, media, fragment, profile, fragment):
            self.radio.on_packet(packet)
        self.assertEqual(self.private, [echo, config, media, fragment])
        self.assertEqual(self.windows, [profile, fragment])

    def test_windows_a2dp_cannot_take_over_the_l2hc_session(self):
        avdtp = bytes.fromhex("02 33 20 0c 00 08 00 01 00 02 07 04 00 19 00 40 00")
        self.radio.windows_command(avdtp)
        self.assertFalse(self.controller)
        self.assertEqual(self.windows[-2], bytes.fromhex("04 13 05 01 33 00 01 00"))
        self.assertEqual(
            self.windows[-1][9:], bytes.fromhex("03 07 08 00 00 00 40 00 04 00 00 00")
        )
        other = bytes.fromhex("04 03 0b 00 34 00") + b"second\x01\x00"
        self.radio.on_packet(other)
        other_request = avdtp[:1] + b"\x34" + avdtp[2:]
        self.radio.windows_command(other_request)
        self.assertEqual(self.controller, [other_request])

    def test_interleaved_fragments_and_fifo_credits_on_one_handle(self):
        first = bytes.fromhex("02 33 20 05 00 03 00 70 00 01")
        last = bytes.fromhex("02 33 10 02 00 02 03")
        profile = bytes.fromhex("02 33 20 05 00 01 00 40 00 04")
        self.radio.send(first)
        self.radio.windows_command(profile)
        self.radio.send(last)
        self.assertEqual(self.controller, [first, last, profile])
        self.radio.on_packet(bytes.fromhex("04 13 05 01 33 00 03 00"))
        self.assertEqual(self.private[-1], bytes.fromhex("04 13 05 01 33 00 02 00"))
        self.assertEqual(self.windows[-1], bytes.fromhex("04 13 05 01 33 00 01 00"))
        self.radio.send(first)
        self.radio.windows_command(profile)
        self.radio.on_packet(self.down)
        self.radio.on_packet(self.up)
        self.radio.windows_command(profile)
        self.assertEqual(self.controller, [first, last, profile, first, profile])
        self.assertEqual(list(self.link.owners), [True])


if __name__ == "__main__":
    unittest.main()
