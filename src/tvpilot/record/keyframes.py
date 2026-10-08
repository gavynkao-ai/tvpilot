"""Choose the frames of a recording worth showing to a model."""

from collections.abc import Sequence
from itertools import pairwise

from tvpilot.record.recording import FrameRecord

SETTLE_SECONDS = 0.4


def select_keyframes(
    frames: Sequence[FrameRecord], *, max_frames: int = 20, settle: float = SETTLE_SECONDS
) -> list[FrameRecord]:
    """Keep the frames where the screen came to rest, evenly thinned to ``max_frames``.

    Recordings store only screen changes, so a frame followed by another change within
    ``settle`` seconds was mid-transition (an animation or a loading screen) and is dropped.
    The last frame is always kept.
    """
    if not frames:
        return []
    settled = [frame for frame, after in pairwise(frames) if after.t - frame.t >= settle]
    settled.append(frames[-1])
    if len(settled) <= max_frames:
        return settled
    if max_frames == 1:
        return [settled[-1]]
    step = (len(settled) - 1) / (max_frames - 1)
    return [settled[round(i * step)] for i in range(max_frames)]
