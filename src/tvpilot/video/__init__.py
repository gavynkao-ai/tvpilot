"""Getting pictures of the TV screen."""

from tvpilot.video.frames import (
    FrameError,
    FrameSource,
    SimulatorFrameSource,
    URLFrameSource,
    encode_jpeg,
    is_blank,
    wait_for_stable,
)

__all__ = [
    "FrameError",
    "FrameSource",
    "SimulatorFrameSource",
    "URLFrameSource",
    "encode_jpeg",
    "is_blank",
    "wait_for_stable",
]
