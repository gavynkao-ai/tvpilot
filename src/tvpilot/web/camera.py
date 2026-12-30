"""The picture settings of the camera in use (exposure, gain, sharpness, ...) in the web UI."""

from typing import TYPE_CHECKING, Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from tvpilot.video.controls import CameraSettings, Control, ControlError

if TYPE_CHECKING:
    from tvpilot.web.app import WebState


class ControlChange(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    value: int = Field(ge=-(2**31), lt=2**31)


def add_camera_routes(app: FastAPI, state: "WebState") -> None:
    def in_use() -> tuple[CameraSettings, int]:
        index = state.connection.camera_index
        settings = state.connection.camera_settings
        if index is None or settings is None:
            raise HTTPException(409, "the screen is not a camera")
        return settings, index

    def listed(index: int, controls: list[Control]) -> dict[str, Any]:
        return {"camera": index, "controls": [control.to_dict() for control in controls]}

    @app.get("/api/camera/controls")
    def get_controls() -> dict[str, Any]:
        settings, index = in_use()
        try:
            with settings.open_controls(index) as controls:
                return listed(index, controls.all())
        except ControlError as e:
            raise HTTPException(503, str(e)) from e

    @app.put("/api/camera/controls")
    def set_control(body: ControlChange) -> dict[str, Any]:
        settings, index = in_use()
        try:
            return listed(index, settings.set(index, {body.name: body.value}))
        except ControlError as e:
            raise HTTPException(400, str(e)) from e

    @app.post("/api/camera/controls/reset")
    def reset_controls() -> dict[str, Any]:
        settings, index = in_use()
        try:
            return listed(index, settings.reset(index))
        except ControlError as e:
            raise HTTPException(503, str(e)) from e
