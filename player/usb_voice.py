"""Pass Windows HCI SCO/eSCO URBs through Bumble's existing libusb handle.

Only interface 1 is ours. The transport's event thread services completions;
commands, events and ACL remain on interface 0. A matching physical alternate
has the same packet capacity and one service interval per ms as virtual USB.
No codec, file sink or microphone capture API is involved.
"""

import asyncio
import logging
from contextlib import suppress

import usb1

if __package__:
    from .usbip_server import IsoPackets, Stall
else:
    from usbip_server import IsoPackets, Stall

LOG = logging.getLogger(__name__)
SCO_IN, SCO_OUT = 0x83, 0x03
# Core Vol 4, Part B. Alternate 6 is a 63-byte transparent packet.
SIZES = (0, 9, 17, 25, 33, 49, 63)


def _settings(handle):
    device = handle.getDevice()
    interval = {usb1.SPEED_FULL: 1, usb1.SPEED_HIGH: 4}.get(device.getDeviceSpeed())
    if not interval:
        return {}
    active = handle.getConfiguration()
    settings = {}
    for config in device.iterConfigurations():
        if config.getConfigurationValue() != active:
            continue
        for interface in config:
            for setting in interface:
                alt = setting.getAlternateSetting()
                if (
                    setting.getNumber() != 1
                    or not alt
                    or setting.getClassTuple() != (0xE0, 1)
                    or setting.getProtocol() != 1
                ):
                    continue
                pipes = [
                    ep
                    for ep in setting
                    if ep.getAttributes() & 3 == 1 and ep.getInterval() == interval
                ]
                if len(pipes) != 2:
                    continue
                sizes = {ep.getMaxPacketSize() for ep in pipes}
                endpoints = {
                    bool(ep.getAddress() & 0x80): ep.getAddress() for ep in pipes
                }
                if len(sizes) == 1 and len(endpoints) == 2:
                    size = sizes.pop()
                    if size in SIZES[1:]:
                        settings[SIZES.index(size)] = (alt, endpoints)
    return settings


def _writes(sizes, full):
    # libusb/os/windows_winusb.c requires contiguous OUT packets. A short
    # packet must end its native transfer; empty intervals carry no bytes.
    run = []
    for size in sizes:
        if size:
            run.append(size)
        if size != full and run:
            yield run
            run = []
    if run:
        yield run


class Voice:
    def __init__(self, transport):
        if transport.sco_interface is not None:
            raise ValueError("SCO already owned by Bumble")
        self.handle = transport.device
        self.settings = _settings(self.handle)
        if not self.settings:
            raise ValueError("No matching USB voice endpoints")
        self.pending = {}
        self.links = set()
        self.active = 0
        self.configured = 0
        self.generation = 0
        self.rx_bytes = self.tx_bytes = self.bad_slots = 0
        self.draining = False
        self.available = True
        self.handle.claimInterface(1)
        LOG.info("USB voice alternates %s", sorted(self.settings))

    def event(self, packet):
        # Only events already routed to Windows reach here. Neither a SET_INTERFACE
        # during enumeration nor an asynchronous ACL connection authorizes voice.
        code = packet[1]
        if len(packet) < 6 or packet[3]:
            return
        handle = int.from_bytes(packet[4:6], "little")
        if code in (3, 0x2C) and len(packet) >= 13 and packet[12] in (0, 2):
            self.links.add(handle)
        elif code == 5 and handle in self.links:
            self.links.remove(handle)
            if not self.links:
                self.stop()

    def _cancel(self, transfer):
        # Completion may have raced cancellation on Bumble's event thread.
        with suppress(usb1.USBError):
            transfer.cancel()

    def stop(self):
        # A disconnect and a subsequent SET_INTERFACE can overlap while
        # cancellations are in flight. Report this stream only once.
        if self.active and not self.draining:
            LOG.info(
                "Voice stop alt=%d rx_bytes=%d tx_bytes=%d bad_slots=%d pending=%d",
                self.active,
                self.rx_bytes,
                self.tx_bytes,
                self.bad_slots,
                len(self.pending),
            )
            self.rx_bytes = self.tx_bytes = self.bad_slots = 0
        self.generation += 1
        self.draining = True
        for transfer in self.pending:
            self._cancel(transfer)
        if not self.pending:
            self._idle()

    def _idle(self):
        # MT6639 exposes zero-byte ISO pipes at alternate 0. WinUSB rejects
        # selecting it with ERROR_IO, including after all completions drain.
        # Stop all I/O, retain the negotiated physical setting until release,
        # and only reuse it after Windows establishes a new synchronous link.
        self.draining = False
        self.active = 0

    async def reset(self):
        self.stop()
        if self.pending:
            await asyncio.wait(list(self.pending.values()), timeout=2)
        if self.pending:
            LOG.warning("Voice interface still draining")
            self.available = False

    async def close(self):
        self.available = False
        self.links.clear()
        await self.reset()
        if not self.pending:
            try:
                self.handle.releaseInterface(1)
            except usb1.USBError as exc:
                LOG.warning("Failed to release USB voice interface: %s", exc)

    def _finish(self, transfer, status, packets, generation):
        done = self.pending.pop(transfer)
        if generation != self.generation:
            status = usb1.TRANSFER_CANCELLED
            if not self.pending:
                self._idle()
        done.set_result((status, packets))

    def _submit(self, endpoint, buffer, sizes):
        loop = asyncio.get_running_loop()
        generation = self.generation

        def completed(transfer):
            # Called by libusb, never touch asyncio objects on this thread.
            status, packets = transfer.getStatus(), ()
            try:
                if status == usb1.TRANSFER_COMPLETED:
                    packets = tuple(
                        None if error else bytes(buf)
                        for error, buf in transfer.iterISO()
                    )
                    if len(packets) != len(sizes) or (
                        not (endpoint & 0x80)
                        and any(
                            not buf or len(buf) != size
                            for buf, size in zip(packets, sizes, strict=True)
                        )
                    ):
                        status = usb1.TRANSFER_ERROR
            finally:
                transfer.doom()  # python-libusb1 frees it after this callback returns.
                loop.call_soon_threadsafe(
                    self._finish, transfer, status, packets, generation
                )

        transfer = self.handle.getTransfer(iso_packets=len(sizes))
        transfer.setIsochronous(
            endpoint,
            buffer,
            callback=completed,
            timeout=1500,
            iso_transfer_length_list=sizes,
        )
        done = loop.create_future()
        transfer.submit()
        self.pending[transfer] = done
        return transfer, done

    async def transfer(self, alt, incoming, data, sizes):
        if (
            not self.available
            or self.draining
            or not self.links
            or alt not in self.settings
            or not sizes
            or any(n < 0 or n > SIZES[alt] for n in sizes)
        ):
            raise Stall
        full = SIZES[alt]
        setting, pipes = self.settings[alt]
        if incoming and any(size != full for size in sizes):
            # WinUSB reads only complete USB frames.
            raise Stall
        operations = []
        generation = self.generation
        try:
            if not self.active:
                if self.configured != setting:
                    self.handle.setInterfaceAltSetting(1, setting)
                    self.configured = setting
                self.active = alt
                LOG.info("Voice start alt=%d", alt)
            if self.active != alt:
                raise Stall
            if incoming:
                operations.append(self._submit(pipes[True], sum(sizes), sizes))
            else:
                offset = 0
                for run in _writes(sizes, full):
                    if len(self.pending) >= 64:
                        raise Stall
                    end = offset + sum(run)
                    operations.append(self._submit(pipes[False], data[offset:end], run))
                    offset = end
                if not operations:
                    await asyncio.sleep(len(sizes) / 1000)
                    return b""
            for _, done in operations:
                status, packets = await asyncio.shield(done)
                if generation != self.generation or status == usb1.TRANSFER_CANCELLED:
                    raise Stall
                if status != usb1.TRANSFER_COMPLETED:
                    raise RuntimeError(f"ISO completion status {status}")
                if incoming:
                    self.rx_bytes += sum(len(packet) for packet in packets if packet)
                    self.bad_slots += packets.count(None)
                    return IsoPackets(packets)
            self.tx_bytes += len(data)
            return b""
        except (usb1.USBError, RuntimeError, ValueError) as exc:
            self.available = False
            self.stop()
            LOG.warning("USB voice disabled: %s", exc)
            raise Stall from exc
        finally:
            for transfer, done in operations:
                if not done.done():
                    self._cancel(transfer)
