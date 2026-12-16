# Request two PIDs for WinClip’s virtual Bluetooth controller and USB headphones

Would you consider assigning 1209:4C36 and 1209:4C37 to the two software-defined USB devices in [WinClip](https://github.com/hyphy-void/WinClip)? The device implementations are open source under the [MIT license](https://github.com/hyphy-void/WinClip/blob/928f4b5201cce4dacc561b15218eac08a1f2e937eb2485e61851849b0f1e4a44/LICENSE).

WinClip exposes two devices concurrently through a local USB/IP server on Windows. The Bluetooth controller enumerates as a Bluetooth HCI device and the headphones enumerate as a USB Audio Class 2.0 playback device. Each has its own device descriptor, serial number, USB/IP connection and lifetime. They use different Windows class drivers. The physical Bluetooth radio retains its manufacturer's USB identity.

- [Bluetooth HCI controller](https://github.com/hyphy-void/WinClip/blob/928f4b5201cce4dacc561b15218eac08a1f2e937eb2485e61851849b0f1e4a44/player/usb_bluetooth.py) is the interface through which Windows can manage other Bluetooth devices while WinClip streams audio to the target headphones.
- [L2HC virtual headphones](https://github.com/hyphy-void/WinClip/blob/928f4b5201cce4dacc561b15218eac08a1f2e937eb2485e61851849b0f1e4a44/player/usb_audio.py) provide an independent playback endpoint. WinClip verifies the USB ancestors and serial number before selecting the endpoint for audio capture.

These devices exist entirely in software. There is no custom PCB or device firmware. Stable, distinct product IDs let Windows identify both devices across reconnects and let the application recognize the intended audio endpoint. Individual ID assignments per user would require each user to rebuild both the application and the USB bridge to keep endpoint matching consistent.

The current private test setup uses the non-unique test PIDs. Distribution builds require separate assigned identities. Please let us know if you would prefer a different pair of PIDs or need additional information about this virtual-device use case.
