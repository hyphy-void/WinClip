"""Offline Hiecho packet and SDP lifetime tests."""

import ctypes as C
import unittest
from unittest.mock import AsyncMock, Mock, patch

from . import _valid, frame, negotiate, refresh, sdp, tlv

SERVICE = bytes.fromhex("3f0101010a000102030405060708090a1265")
PROFILE = bytes.fromhex("3f050109090000015a81e8030102052190")
AUDIO = bytes.fromhex("3f080a010400130000000201000103020081010406001801180118019a08")


def response(request):
    return frame(request[1], request[2], tlv(127, b"\x00"), 0xF3)


class EchoTests(unittest.IsolatedAsyncioTestCase):
    async def test_offline_first_ping(self):
        offline = OSError("offline")
        offline.winerror = 121
        radio = Mock(echo=AsyncMock(side_effect=offline))
        with self.assertRaises(OSError):
            await negotiate(radio)
        radio.echo.assert_awaited_once_with(SERVICE)

    async def test_requests(self):
        radio = Mock(echo=AsyncMock(side_effect=response))
        with patch("native.hiecho.asyncio.sleep", new_callable=AsyncMock):
            self.assertEqual(await negotiate(radio), [True] * 3)
            self.assertEqual(await refresh(radio), [True])
        requests = [item.args[0] for item in radio.echo.await_args_list]
        self.assertEqual(requests, [SERVICE, PROFILE, AUDIO, PROFILE])
        self.assertTrue(all(len(data) <= 44 for data in requests))

    async def test_plain_echo_or_timeout_does_not_claim_success(self):
        radio = Mock(
            echo=AsyncMock(side_effect=[SERVICE, TimeoutError(), response(AUDIO)])
        )
        with (
            patch("native.hiecho.asyncio.sleep", new_callable=AsyncMock),
            self.assertLogs("native.hiecho"),
        ):
            self.assertEqual(await negotiate(radio), [False, False, True])

    def test_response_validation(self):
        good = response(PROFILE)
        self.assertTrue(_valid(PROFILE, good))
        self.assertFalse(_valid(SERVICE, good))
        self.assertFalse(_valid(PROFILE, good[:-1] + bytes([good[-1] ^ 1])))
        self.assertFalse(_valid(PROFILE, frame(5, 1, b"\x09\x03\x00\x01", 0xF3)))
        self.assertFalse(_valid(PROFILE, b""))


class SdpTests(unittest.TestCase):
    def test_register_and_delete_on_error(self):
        calls = []

        def set_service(query, op, flags):
            q = C.cast(query, C.POINTER(sdp._Query)).contents
            self.assertEqual(q.namespace, 16)
            blob = q.blob.contents
            data = sdp._Service.from_address(blob.data)
            self.assertEqual(bytes(data.record), sdp.RECORD)
            self.assertEqual(data.length, len(sdp.RECORD))
            self.assertEqual(data.version[0], 1)
            if op == sdp.REGISTER:
                data.handle[0] = 37
            else:
                self.assertEqual(data.handle[0], 37)
            calls.append(op)
            return 0

        with patch.object(sdp, "WS") as ws:
            ws.WSAStartup.return_value = 0
            ws.WSASetServiceW.side_effect = set_service
            with self.assertRaisesRegex(RuntimeError, "disconnected"), sdp.advertise():
                raise RuntimeError("disconnected")
            ws.WSACleanup.assert_called_once()
        self.assertEqual(calls, [sdp.REGISTER, sdp.DELETE])

    def test_invalid_addresses(self):
        for address, service in [(-1, 0xFE35), (2**48, 0xFE35), (0, 2**16)]:
            with self.assertRaises(ValueError):
                sdp.lookup(address, service)


if __name__ == "__main__":
    unittest.main()
