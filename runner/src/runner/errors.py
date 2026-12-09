"""Errors shared by the pipeline and its stages."""


class StageNotBuilt(NotImplementedError):
    """The stage exists in the pipeline but has no implementation yet."""


class StageFailed(RuntimeError):
    """A stage could not finish; the message says why and is stored in run.json."""
