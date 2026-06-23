from catcam.state.types import CameraState

__all__ = ["CameraState", "CameraStateMachine", "get_state_machine"]


def __getattr__(name: str):
    if name in {"CameraStateMachine", "get_state_machine"}:
        from catcam.state.machine import CameraStateMachine, get_state_machine

        exports = {
            "CameraStateMachine": CameraStateMachine,
            "get_state_machine": get_state_machine,
        }
        return exports[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
