"""Issue detection: watch the screen for known-bad screens (from a video) and record each one."""

from tvpilot.issues.features import FeatureError, Signature, signature, similarity
from tvpilot.issues.patterns import Match, Pattern, PatternError, PatternStore
from tvpilot.issues.store import Issue, IssueError, IssueStore, default_data_dir
from tvpilot.issues.watcher import IssueWatcher, WatchSettings

__all__ = [
    "FeatureError",
    "Issue",
    "IssueError",
    "IssueStore",
    "IssueWatcher",
    "Match",
    "Pattern",
    "PatternError",
    "PatternStore",
    "Signature",
    "WatchSettings",
    "default_data_dir",
    "signature",
    "similarity",
]
