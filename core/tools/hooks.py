"""
Tool Hooks
==========
Observability hooks for monitoring and logging tool execution.
"""

import time
from asyncio import CancelledError
from inspect import isawaitable
from typing import Any, Callable, Dict, List

from ..policies import AgentSpec


def build_tool_hooks(spec: AgentSpec) -> List[Callable]:
    """
    Build tool hooks based on observability policy.

    Args:
        spec: Agent specification with observability policy

    Returns:
        List of hook functions
    """
    hooks: List[Callable] = []

    if spec.observability.log_tool_calls:
        hooks.append(_create_logger_hook(spec))

    if spec.observability.collect_metrics:
        hooks.append(_create_metrics_hook())

    return hooks


def _observe_call(
    function_call: Callable,
    arguments: Dict[str, Any],
    on_finish: Callable[[Any, BaseException | None], None],
) -> Any:
    """Observe the result of Agno's sync or async middleware continuation."""
    try:
        result = function_call(**arguments)
    except (Exception, CancelledError) as error:
        on_finish(None, error)
        raise

    if isawaitable(result):
        # Agno awaits this return value from sync hooks on its async tool path.
        async def observe_async() -> Any:
            try:
                value = await result
            except (Exception, CancelledError) as error:
                on_finish(None, error)
                raise
            on_finish(value, None)
            return value

        return observe_async()

    on_finish(result, None)
    return result


def _create_logger_hook(spec: AgentSpec) -> Callable:
    """Create a logging hook for tool calls."""

    def logger_hook(
        function_name: str,
        function_call: Callable,
        arguments: Dict[str, Any],
    ) -> Any:
        """
        Hook that logs function calls and measures execution time.

        Args:
            function_name: Name of the function being called
            function_call: The actual function to call
            arguments: Arguments passed to the function

        Returns:
            The result of the function call
        """
        from agno.utils.log import logger

        # Log function start
        if spec.observability.debug_mode:
            logger.debug(f"[TOOL] Starting: {function_name}")
            logger.debug(f"[TOOL] Arguments: {arguments}")

        start_time = time.perf_counter()

        def log_finish(result: Any, error: BaseException | None) -> None:
            duration = time.perf_counter() - start_time
            if error is not None:
                logger.error(f"[TOOL] {function_name} failed after {duration:.2f}s: {error}")
                return
            logger.info(f"[TOOL] {function_name} completed in {duration:.2f}s")

            if spec.observability.log_tool_results and spec.observability.debug_mode:
                # Truncate result for logging
                result_str = str(result)
                if len(result_str) > 500:
                    result_str = result_str[:500] + "..."
                logger.debug(f"[TOOL] Result: {result_str}")

        return _observe_call(function_call, arguments, log_finish)

    return logger_hook


def _create_metrics_hook() -> Callable:
    """Create a metrics collection hook for tool calls."""

    # Simple in-memory metrics storage
    metrics: Dict[str, List[Dict[str, Any]]] = {}

    def metrics_hook(
        function_name: str,
        function_call: Callable,
        arguments: Dict[str, Any],
    ) -> Any:
        """
        Hook that collects execution metrics.

        Args:
            function_name: Name of the function being called
            function_call: The actual function to call
            arguments: Arguments passed to the function

        Returns:
            The result of the function call
        """
        timestamp = time.time()
        start_time = time.perf_counter()

        def record_finish(_result: Any, error: BaseException | None) -> None:
            metrics.setdefault(function_name, []).append(
                {
                    "timestamp": timestamp,
                    "duration_seconds": time.perf_counter() - start_time,
                    "success": error is None,
                    "error": str(error) if error is not None else None,
                }
            )

        return _observe_call(function_call, arguments, record_finish)

    return metrics_hook


def create_delegation_hook() -> Callable:
    """Create a hook specifically for team delegation logging."""

    def delegation_hook(
        function_name: str,
        function_call: Callable,
        arguments: Dict[str, Any],
    ) -> Any:
        """Hook that logs team delegation events."""
        from agno.utils.log import logger

        if function_name != "delegate_task_to_member":
            return function_call(**arguments)

        member_id = arguments.get("member_id", "unknown")
        task = arguments.get("task", "")[:100]
        logger.info(f"[TEAM] Delegating to {member_id}: {task}...")

        def log_finish(_result: Any, error: BaseException | None) -> None:
            if error is None:
                logger.info(f"[TEAM] Delegation to {member_id} completed")

        return _observe_call(function_call, arguments, log_finish)

    return delegation_hook
