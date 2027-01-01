"""What TVPilot can do, in a form the chat's model can read and use.

``FEATURES`` lists the web API's features with the values each one takes. The chat puts
:func:`catalogue` in its prompt, the model answers with a ``use`` action naming a feature, and
:func:`checked` turns that into the request the browser sends. A test compares the list with the
web server's routes, so a new route has to be added here or to ``NOT_FOR_CHAT``.
"""

import json
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import quote, urlencode

Confirm = Literal["never", "once", "always"]
"""When the user has to say yes: never (it only reads), once per message, or every time."""

ParamType = Literal["string", "integer", "number", "boolean", "array"]
_PYTHON_TYPES: dict[str, type | tuple[type, ...]] = {
    "string": str,
    "integer": int,
    "number": (int, float),
    "boolean": bool,
    "array": list,
}


@dataclass(frozen=True)
class Feature:
    name: str
    title: str  # shown to the user; translated in web/static/i18n.js
    method: str
    path: str  # ``{name}`` parts are filled from the values
    required: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()
    confirm: Confirm = "once"
    note: str = ""  # more for the model than the title says


PARAMS: dict[str, ParamType] = {
    "id": "string",
    "name": "string",
    "text": "string",
    "path": "string",
    "pattern": "string",
    "status": "string",
    "note": "string",
    "source": "string",
    "address": "string",
    "kind": "string",
    "replace": "string",
    "style": "string",
    "newline": "string",
    "index": "integer",
    "value": "integer",
    "baud": "integer",
    "min_hits": "integer",
    "threshold": "number",
    "frozen_minutes": "number",
    "duration": "number",
    "enabled": "boolean",
    "on": "boolean",
    "ai": "boolean",
    "dtr": "boolean",
    "rts": "boolean",
    "keys": "array",
    "keywords": "array",
}

FEATURES: tuple[Feature, ...] = (
    # the TV and its screen
    Feature("status", "Read TVPilot's status", "GET", "/api/status", confirm="never"),
    Feature("list_apps", "List the TV's apps", "GET", "/api/apps", confirm="never"),
    Feature(
        "type_text",
        "Type text on the TV",
        "POST",
        "/api/type",
        ("text",),
        note="into the on-screen keyboard that is open",
    ),
    Feature("connection", "Read the connection", "GET", "/api/connection", confirm="never"),
    Feature(
        "find_tvs",
        "Look for TVs on the network",
        "GET",
        "/api/connection/discover",
        confirm="never",
    ),
    Feature("find_cameras", "Look for cameras", "GET", "/api/connection/cameras", confirm="never"),
    Feature(
        "connect_tv",
        "Connect to another TV",
        "PUT",
        "/api/connection/device",
        ("address",),
        confirm="always",
        note='an IP address, or "sim" for the simulator',
    ),
    Feature(
        "choose_screen",
        "Change the screen source",
        "PUT",
        "/api/connection/screen",
        ("kind",),
        ("index",),
        confirm="always",
        note="kind: camera (with its index), simulator, or none",
    ),
    Feature(
        "camera_settings",
        "Read the camera settings",
        "GET",
        "/api/camera/controls",
        confirm="never",
        note="names, values and ranges: exposure, gain, sharpness, white balance, ...",
    ),
    Feature(
        "set_camera",
        "Change a camera setting",
        "PUT",
        "/api/camera/controls",
        ("name", "value"),
        note="read camera_settings first for the name and range",
    ),
    Feature(
        "reset_camera",
        "Reset the camera settings",
        "POST",
        "/api/camera/controls/reset",
        confirm="always",
    ),
    # specs, recording, menus
    Feature("read_spec", "Read a saved spec", "GET", "/api/specs/{path}", ("path",), (), "never"),
    Feature(
        "save_spec",
        "Save a spec file",
        "PUT",
        "/api/specs/{path}",
        ("path", "text"),
        confirm="always",
        note="text: the whole spec as YAML; path ends in .yaml; replaces a file of that name",
    ),
    Feature(
        "start_recording",
        "Start recording",
        "POST",
        "/api/record/start",
        note="records the keys the user presses on the page's remote, to make a spec of them",
    ),
    Feature(
        "stop_recording",
        "Stop recording and write a spec",
        "POST",
        "/api/record/stop",
        (),
        ("name", "ai", "style"),
        note="ai: add checkpoints with the model; style: exact or goals",
    ),
    Feature("list_menus", "Read the remembered menus", "GET", "/api/menus", confirm="never"),
    Feature(
        "forget_menus",
        "Forget an app's menus",
        "DELETE",
        "/api/menus/{id}",
        ("id",),
        confirm="always",
        note="id: the app's ID",
    ),
    # watching, issues
    Feature("watch_status", "Read the watch status", "GET", "/api/watch", confirm="never"),
    Feature(
        "start_watching",
        "Start watching",
        "POST",
        "/api/watch/start",
        note="for the patterns, log triggers and frozen-screen time already set",
    ),
    Feature("stop_watching", "Stop watching", "POST", "/api/watch/stop"),
    Feature(
        "set_frozen_time",
        "Set the frozen-screen time",
        "PUT",
        "/api/watch/settings",
        ("frozen_minutes",),
        note="0 turns it off",
    ),
    Feature("list_issues", "List the issues found", "GET", "/api/issues", confirm="never"),
    Feature("read_issue", "Read an issue", "GET", "/api/issues/{id}", ("id",), (), "never"),
    Feature(
        "read_issue_log",
        "Read an issue's log",
        "GET",
        "/api/issues/{id}/log.txt",
        ("id",),
        (),
        "never",
    ),
    Feature(
        "update_issue",
        "Update an issue",
        "PATCH",
        "/api/issues/{id}",
        ("id",),
        ("status", "note"),
        note="status: open or closed",
    ),
    Feature(
        "delete_issue",
        "Delete an issue",
        "DELETE",
        "/api/issues/{id}",
        ("id",),
        confirm="always",
    ),
    Feature("list_patterns", "List the screen patterns", "GET", "/api/patterns", confirm="never"),
    Feature(
        "update_pattern",
        "Change a screen pattern",
        "PATCH",
        "/api/patterns/{id}",
        ("id",),
        ("name", "threshold", "min_hits", "enabled", "keys"),
        note="threshold 0.5-1.0: how similar; enabled false turns it off",
    ),
    Feature(
        "delete_pattern",
        "Delete a screen pattern",
        "DELETE",
        "/api/patterns/{id}",
        ("id",),
        confirm="always",
    ),
    Feature("list_triggers", "List the log triggers", "GET", "/api/log-triggers", confirm="never"),
    Feature(
        "update_trigger",
        "Change a log trigger",
        "PATCH",
        "/api/log-triggers/{id}",
        ("id",),
        ("name", "pattern", "enabled"),
    ),
    Feature(
        "delete_trigger",
        "Delete a log trigger",
        "DELETE",
        "/api/log-triggers/{id}",
        ("id",),
        confirm="always",
    ),
    # debug logs and consoles
    Feature("list_logs", "List the open debug logs", "GET", "/api/logs", confirm="never"),
    Feature("list_ports", "List the serial ports", "GET", "/api/logs/ports", confirm="never"),
    Feature(
        "open_log",
        "Open a debug log",
        "POST",
        "/api/logs",
        ("source",),
        ("name",),
        confirm="always",
        note="source: sim, serial:/dev/ttyUSB0?baud=115200, telnet://host, or ssh://user@host; "
        "a password is never asked for or passed on here",
    ),
    Feature(
        "watch_keywords",
        "Look for keywords in the debug logs",
        "PUT",
        "/api/logs/keywords",
        ("keywords",),
        note="words or regular expressions. From then on you, and the agent at every turn of a "
        "goal, are shown the new lines with them; [] ends it. It raises no issue: see trigger",
    ),
    Feature(
        "search_log",
        "Search the debug logs",
        "GET",
        "/api/logs/search",
        ("text",),
        (),
        "never",
        note="all lines kept; a word or a regular expression",
    ),
    Feature(
        "read_log",
        "Read a debug log",
        "GET",
        "/api/logs/{id}/download",
        ("id",),
        (),
        "never",
    ),
    Feature(
        "close_log", "Close a debug log", "DELETE", "/api/logs/{id}", ("id",), confirm="always"
    ),
    Feature(
        "clear_log",
        "Clear a debug log",
        "POST",
        "/api/logs/{id}/clear",
        ("id",),
        confirm="always",
    ),
    Feature(
        "log_to_file",
        "Save a debug log to a file",
        "POST",
        "/api/logs/{id}/file",
        ("id", "on"),
    ),
    Feature(
        "send_to_console",
        "Send a command to the TV's console",
        "POST",
        "/api/logs/{id}/send",
        ("id", "text"),
        confirm="always",
    ),
    Feature(
        "list_commands", "List the saved commands", "GET", "/api/logs/commands", (), (), "never"
    ),
    Feature(
        "save_command",
        "Save a console command",
        "PUT",
        "/api/logs/commands",
        ("name", "text"),
        ("replace",),
        confirm="always",
    ),
    Feature(
        "run_command",
        "Run a saved command on the TV's console",
        "POST",
        "/api/logs/{id}/run",
        ("id", "name"),
        confirm="always",
    ),
    Feature(
        "delete_command",
        "Delete a saved command",
        "DELETE",
        "/api/logs/commands/{name}",
        ("name",),
        confirm="always",
    ),
    Feature(
        "set_newline",
        "Set a console's line ending",
        "PATCH",
        "/api/logs/{id}",
        ("id", "newline"),
        note="cr, lf, or crlf",
    ),
    Feature(
        "serial_settings",
        "Read the serial settings",
        "GET",
        "/api/logs/{id}/serial",
        ("id",),
        (),
        "never",
    ),
    Feature(
        "set_baud",
        "Set the serial speed",
        "PUT",
        "/api/logs/{id}/serial",
        ("id", "baud"),
        confirm="always",
        note="the other serial settings go back to 8N1 without flow control",
    ),
    Feature(
        "serial_break",
        "Send a serial break",
        "POST",
        "/api/logs/{id}/break",
        ("id",),
        ("duration",),
        confirm="always",
    ),
    Feature(
        "serial_lines",
        "Set the serial DTR and RTS lines",
        "POST",
        "/api/logs/{id}/lines",
        ("id",),
        ("dtr", "rts"),
        confirm="always",
    ),
    # feature requests
    Feature("list_requests", "List the feature requests", "GET", "/api/requests", confirm="never"),
    Feature(
        "update_request",
        "Open or close a feature request",
        "PATCH",
        "/api/requests/{id}",
        ("id", "status"),
        note="status: open or closed",
    ),
    Feature(
        "delete_request",
        "Delete a feature request",
        "DELETE",
        "/api/requests/{id}",
        ("id",),
        confirm="always",
    ),
)
BY_NAME = {feature.name: feature for feature in FEATURES}

# Features the chat has its own action for ("launch", "run", ...).
CHAT_ACTIONS = (
    ("POST", "/api/press"),
    ("POST", "/api/launch"),
    ("POST", "/api/goal"),
    ("POST", "/api/menus/scan"),
    ("POST", "/api/menus/goto"),
    ("POST", "/api/run"),
    ("GET", "/api/specs"),  # in every prompt
    ("POST", "/api/log-triggers"),
    ("POST", "/api/patterns/from-screen"),
    ("POST", "/api/patterns/from-attachment"),
    ("POST", "/api/requests"),
)

# Left to the user on purpose, with the reason.
NOT_FOR_CHAT: dict[tuple[str, str], str] = {
    ("GET", "/api/settings/model"): "the model's own settings and key",
    ("PUT", "/api/settings/model"): "the model's own settings and key",
    ("DELETE", "/api/settings/model"): "the model's own settings and key",
    ("POST", "/api/settings/model/list"): "the model's own settings and key",
    ("POST", "/api/settings/model/test"): "the model's own settings and key",
    ("POST", "/api/requests/{id}/implement"): "changes TVPilot's code; needs an API key",
    ("GET", "/api/requests/{id}/diff"): "for the user to review",
    ("POST", "/api/requests/{id}/merge"): "changes TVPilot's code",
    ("POST", "/api/requests/{id}/discard"): "changes TVPilot's code",
    ("POST", "/api/stop"): "the Stop button",
    ("GET", "/api/screen.jpg"): "the screen is in every prompt",
    ("GET", "/api/stream.mjpg"): "the live view",
    ("GET", "/api/events"): "the page's own feed",
    ("GET", "/api/reports/{id}"): "the last run is in every prompt",
    ("GET", "/api/chat"): "the chat itself",
    ("DELETE", "/api/chat"): "the chat itself",
    ("POST", "/api/chat"): "the chat itself",
    ("POST", "/api/chat/continue"): "the chat itself",
    ("POST", "/api/chat/attachments"): "file upload",
    ("GET", "/api/chat/attachments/{id}/preview.jpg"): "a picture for the page",
    ("POST", "/api/patterns"): "file upload",
    ("GET", "/api/patterns/{id}/frames/{id}"): "a picture for the page",
    ("DELETE", "/api/patterns/{id}/frames/{id}"): "needs a look at the pictures",
    ("POST", "/api/logs/{id}/write"): "single keys typed in the terminal view",
    ("GET", "/api/logs/{id}/raw"): "the hex view",
    ("GET", "/api/logs/{id}/stream"): "the page's own feed",
}


def catalogue() -> str:
    """The features as prompt text: one line each, optional values marked with "?"."""
    lines = []
    for feature in FEATURES:
        values = [f"{name}: {PARAMS[name]}" for name in feature.required]
        values += [f"{name}?: {PARAMS[name]}" for name in feature.optional]
        note = f" ({feature.note})" if feature.note else ""
        lines.append(f"- {feature.name}({', '.join(values)}): {feature.title}{note}")
    return "\n".join(lines)


def checked(name: Any, args: Any) -> dict[str, Any]:
    """The ``use`` action for a feature, with the request that does it. Raises ValueError."""
    feature = BY_NAME.get(name) if isinstance(name, str) else None
    if feature is None:
        raise ValueError(f"unknown feature {name!r}; use one of: {', '.join(BY_NAME)}")
    if isinstance(args, str):  # the chat's schema has it as text
        try:
            args = json.loads(args) if args.strip() else None
        except ValueError as e:
            raise ValueError(f'"args" must be a JSON object: {e}') from e
    if args is not None and not isinstance(args, dict):
        raise ValueError('"args" must be an object')
    known = (*feature.required, *feature.optional)
    # Models fill in fields they have no value for: null and "" mean the field was left out.
    values = {k: v for k, v in (args or {}).items() if v is not None and v != ""}
    unknown = [key for key in values if key not in known]
    if unknown:
        raise ValueError(f"{name} does not take {', '.join(unknown)}")
    missing = [key for key in feature.required if key not in values]
    if missing:
        raise ValueError(f"{name} needs {', '.join(missing)} in args")
    values = {key: _typed(key, value) for key, value in values.items()}
    body = dict(values)
    path = feature.path
    for key in known:
        if f"{{{key}}}" in path:
            path = path.replace(f"{{{key}}}", _path_part(key, str(body.pop(key))))
    if feature.method == "GET" and body:
        path += "?" + urlencode(body)
    return {
        "type": "use",
        "feature": feature.name,
        "title": feature.title,
        "args": values,
        "method": feature.method,
        "path": path,
        "body": body if feature.method != "GET" and (known or feature.method == "PUT") else None,
    }


def _typed(key: str, value: Any) -> Any:
    kind = PARAMS[key]
    if kind == "string" and isinstance(value, int) and not isinstance(value, bool):
        return str(value)  # an ID written as a number
    wanted = _PYTHON_TYPES[kind]
    if not isinstance(value, wanted) or (isinstance(value, bool) and kind != "boolean"):
        raise ValueError(f"{key} must be a {kind}")
    return value


def _path_part(key: str, value: str) -> str:
    """A value inside a path: it must not reach another route. Only spec paths have folders."""
    parts = value.split("/") if key == "path" else [value]
    if any(part in ("", ".", "..") for part in parts):
        raise ValueError(f"invalid {key} {value!r}")
    return "/".join(quote(part, safe="") for part in parts)
