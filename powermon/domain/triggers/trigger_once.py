from . import Trigger


class TriggerOnce(Trigger):
    """Ready on startup with no further deadline after the first dispatch."""

    def is_due(self) -> bool:
        return self.last_run is None
