"""Reading a USB camera or capture card on Linux through V4L2 itself, without OpenCV's reader.

The kernel marks a frame whose data was lost on the USB link. OpenCV ignores the mark and
returns the frame anyway, with everything after the gap shifted sideways (seen on a Raspberry
Pi 4: about one frame in ten). :class:`V4L2Capture` has the part of ``cv2.VideoCapture``'s
interface that :mod:`tvpilot.video.capture` uses, and skips those frames.
"""

import contextlib
import mmap
import os
import select
import struct
import sys
import time
from typing import Any

import numpy as np

BUFFERS = 4
READ_SECONDS = 2.0  # how long a read may take to get an undamaged frame
FPS = 30
WIDTH, HEIGHT = 3, 4  # the numbers of cv2.CAP_PROP_FRAME_WIDTH and _HEIGHT

# From linux/videodev2.h, as laid out on 64-bit systems. Integers are native-endian.
CAPTURE_TYPE = 1  # V4L2_BUF_TYPE_VIDEO_CAPTURE
MEMORY_MMAP = 1
FLAG_ERROR = 0x40
CAP_VIDEO_CAPTURE = 0x1
CAP_STREAMING = 0x04000000
YUYV = int.from_bytes(b"YUYV", "little")
MJPG = int.from_bytes(b"MJPG", "little")

FORMAT_SIZE, BUFFER_SIZE, REQUEST_SIZE, PARM_SIZE, CAPABILITY_SIZE = 208, 88, 20, 204, 104
BUFFER = struct.Struct("=5I4x16x16xIIQ3I4x")  # index, type, bytesused, flags, field, sequence,
# memory, offset, length, reserved, request_fd


def ioctl_code(direction: int, number: int, size: int) -> int:
    """A V4L2 request number: direction 1 writes, 2 reads, 3 does both."""
    return direction << 30 | size << 16 | ord("V") << 8 | number


QUERYCAP = ioctl_code(2, 0, CAPABILITY_SIZE)
S_FMT = ioctl_code(3, 5, FORMAT_SIZE)
REQBUFS = ioctl_code(3, 8, REQUEST_SIZE)
QUERYBUF = ioctl_code(3, 9, BUFFER_SIZE)
QBUF = ioctl_code(3, 15, BUFFER_SIZE)
DQBUF = ioctl_code(3, 17, BUFFER_SIZE)
STREAMON = ioctl_code(1, 18, 4)
STREAMOFF = ioctl_code(1, 19, 4)
S_PARM = ioctl_code(3, 22, PARM_SIZE)


def supported() -> bool:
    """Whether the structures above are the ones this system uses."""
    return sys.platform.startswith("linux") and sys.maxsize > 2**32


class V4L2Capture:
    """``/dev/video<index>``, streaming from the first read on. Never raises: like
    ``cv2.VideoCapture``, a device that cannot be used is not opened, and a failed read says so.
    """

    def __init__(self, index: int, cv2: Any) -> None:
        self._cv2 = cv2
        self._size = (1280, 720)
        self._maps: list[mmap.mmap] = []
        self._streaming = False
        self._pixel_format = self._stride = 0
        self.damaged = 0  # frames skipped so far
        self.readable = True  # False once the device turned out to have no format for this
        self._fd = -1
        if not supported():
            return
        try:
            self._fd = os.open(f"/dev/video{index}", os.O_RDWR | os.O_NONBLOCK)
            capability = self._ioctl(QUERYCAP, bytearray(CAPABILITY_SIZE))
            [caps] = struct.unpack_from("=I", capability, 88)  # device_caps: of this node
            if not (caps & CAP_VIDEO_CAPTURE and caps & CAP_STREAMING):
                self.release()  # e.g. the camera's metadata node
        except OSError:
            self.release()

    def isOpened(self) -> bool:
        return self._fd >= 0

    def set(self, prop: int, value: float) -> bool:
        """The size to ask for; used when the stream starts."""
        width, height = self._size
        if prop == WIDTH:
            self._size = (int(value), height)
        elif prop == HEIGHT:
            self._size = (width, int(value))
        else:
            return False
        return True

    def grab(self) -> bool:
        """Drop the frames waiting in the buffers: they were taken before this call."""
        if not self._streaming:
            return False
        try:
            for _ in range(BUFFERS):
                if not self._ready(0):
                    break
                self._queue(self._dequeue()[0])
        except OSError:
            return False
        return True

    def read(self) -> tuple[bool, Any]:
        """The next undamaged frame, as BGR."""
        if self._fd < 0:
            return False, None
        deadline = time.monotonic() + READ_SECONDS
        try:
            if not self._streaming:
                self._start()
            while (left := deadline - time.monotonic()) > 0:
                if not self._ready(left):
                    break
                index, used, flags = self._dequeue()
                try:
                    image = None if flags & FLAG_ERROR else self._decode(index, used)
                finally:
                    self._queue(index)
                if image is not None:
                    return True, image
                self.damaged += 1
        except OSError:  # unplugged, or in use by another program
            pass
        return False, None

    def release(self) -> None:
        if self._streaming:
            self._streaming = False
            with contextlib.suppress(OSError):  # the device is gone
                self._ioctl(STREAMOFF, bytearray(struct.pack("=I", CAPTURE_TYPE)))
        for buffer in self._maps:
            buffer.close()
        self._maps.clear()
        if self._fd >= 0:
            os.close(self._fd)
            self._fd = -1

    def _start(self) -> None:
        for wanted in (YUYV, MJPG):
            data = bytearray(FORMAT_SIZE)
            struct.pack_into("=I4x3I", data, 0, CAPTURE_TYPE, *self._size, wanted)
            self._ioctl(S_FMT, data)
            width, height, self._pixel_format, _, self._stride = struct.unpack_from("=5I", data, 8)
            if self._pixel_format == wanted:
                break
        else:
            self.readable = False
            raise OSError("no pixel format this can read")
        self._size = (width, height)
        parm = bytearray(PARM_SIZE)
        struct.pack_into("=5I", parm, 0, CAPTURE_TYPE, 0, 0, 1, FPS)
        with contextlib.suppress(OSError):  # a device with a fixed frame rate
            self._ioctl(S_PARM, parm)
        request = bytearray(REQUEST_SIZE)
        struct.pack_into("=3I", request, 0, BUFFERS, CAPTURE_TYPE, MEMORY_MMAP)
        self._ioctl(REQBUFS, request)
        for index in range(struct.unpack_from("=I", request)[0]):
            values = BUFFER.unpack(self._ioctl(QUERYBUF, self._buffer(index)))
            offset, length = values[7], values[8]
            self._maps.append(mmap.mmap(self._fd, length, offset=offset))
            self._queue(index)
        self._ioctl(STREAMON, bytearray(struct.pack("=I", CAPTURE_TYPE)))
        self._streaming = True

    def _decode(self, index: int, used: int) -> Any:
        """The frame in a buffer as a BGR array of its own, or None if part of it is missing."""
        width, height = self._size
        data = np.frombuffer(self._maps[index], np.uint8, count=used).copy()
        if self._pixel_format == MJPG:
            return self._cv2.imdecode(data, self._cv2.IMREAD_COLOR) if used else None
        if used < self._stride * height:
            return None
        rows = data[: self._stride * height].reshape(height, self._stride)[:, : width * 2]
        pixels = np.ascontiguousarray(rows).reshape(height, width, 2)
        return self._cv2.cvtColor(pixels, self._cv2.COLOR_YUV2BGR_YUYV)

    # The system calls, apart so that tests can stand in for a device.

    def _ready(self, seconds: float) -> bool:
        return bool(select.select([self._fd], [], [], seconds)[0])

    def _dequeue(self) -> tuple[int, int, int]:
        """The oldest filled buffer: its index, bytes used, and flags."""
        index, _, used, flags, *_ = BUFFER.unpack(self._ioctl(DQBUF, self._buffer(0)))
        return index, used, flags

    def _queue(self, index: int) -> None:
        self._ioctl(QBUF, self._buffer(index))

    @staticmethod
    def _buffer(index: int) -> bytearray:
        return bytearray(BUFFER.pack(index, CAPTURE_TYPE, 0, 0, 0, 0, MEMORY_MMAP, 0, 0, 0, 0))

    def _ioctl(self, request: int, data: bytearray) -> bytearray:
        import fcntl  # noqa: PLC0415 - not on Windows

        fcntl.ioctl(self._fd, request, data)
        return data
