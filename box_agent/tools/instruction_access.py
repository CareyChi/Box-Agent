"""Activate instructions only after a file tool has authorized its target."""

from pathlib import Path

from ..project_instructions import ProjectInstructionError, activate_project_instructions
from .base import ToolResult


async def instruction_access(path: Path, *, is_directory=False, for_write=False) -> ToolResult | None:
    try:
        activation = await activate_project_instructions(path, is_directory=is_directory, for_write=for_write)
    except ProjectInstructionError as error:
        return ToolResult(success=False, error=str(error), raw_output={"code": error.code,
                          "diagnostics": [item.to_dict() for item in error.diagnostics]})
    if activation is not None and activation.retry_required:
        return ToolResult(success=False, error="PROJECT_INSTRUCTIONS_CHANGED: Read the new scoped instructions before retrying this write.",
                          content=activation.snapshot.prompt, raw_output={"code": "PROJECT_INSTRUCTIONS_CHANGED",
                          "revision": activation.snapshot.revision})
    return None
