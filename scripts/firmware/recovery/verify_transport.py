"""Compare a host fastboot client's RAM-boot payload to the FIT, using a local TCP sink only."""

import argparse
from pathlib import Path
import socket
import subprocess
import tempfile


def capture(client, fit):
    # There is deliberately no option for specifying a USB serial, remote address or command.
    with socket.socket() as server, tempfile.TemporaryDirectory() as folder:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        server.settimeout(8)
        endpoint = "tcp:127.0.0.1:" + str(server.getsockname()[1])
        with subprocess.Popen(
            [client, "-s", endpoint, "boot", fit],
            cwd=folder,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ) as process:
            try:
                sock, _ = server.accept()
                with sock:
                    sock.settimeout(8)

                    def read(n):
                        data = bytearray()
                        while len(data) < n:
                            chunk = sock.recv(n - len(data))
                            if not chunk:
                                raise ValueError("incomplete fastboot frame")
                            data.extend(chunk)
                        return data

                    def frame():
                        n = int.from_bytes(read(8), "big")
                        if not 0 < n <= 32 << 20:
                            raise ValueError("invalid frame size")
                        return read(n)

                    def reply(data):
                        sock.sendall(len(data).to_bytes(8, "big") + data)

                    sock.sendall(b"FB01")
                    if read(4) != b"FB01":
                        raise ValueError("no fastboot handshake")
                    command = frame()
                    if not command.startswith(b"download:") or len(command) != 17:
                        raise ValueError("expected RAM download")
                    length = int(command[9:], 16)
                    if not 0 < length <= 32 << 20:
                        raise ValueError("payload outside the board's RAM buffer")
                    reply(b"DATA" + command[9:])
                    data = bytearray()
                    while len(data) < length:
                        data.extend(frame())
                    # Terminate at the transfer boundary; never accept a boot command.
                    reply(b"FAILdiagnostic sink; no execution")
                    if len(data) != length:
                        raise ValueError("payload size mismatch")
                    return data
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=5)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("client", type=Path, help="path to the host fastboot executable")
    ap.add_argument("probe", type=Path)
    args = ap.parse_args()
    image = (args.probe / "diagnostic-only.itb").resolve(strict=True)
    original = image.read_bytes()
    payload = capture(args.client.resolve(strict=True), image)
    print(
        f"fit={len(original)} payload={len(payload)} unchanged={original == payload} "
        f"android_header={payload.startswith(b'ANDROID!')} fit_offset={payload.find(original)}"
    )
    if payload != original:
        raise SystemExit("RAM boot not validated: fastboot changed the diagnostic FIT")
