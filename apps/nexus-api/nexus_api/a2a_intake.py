"""Execution contract for this host's authenticated A2A send routes."""

from pydantic import Field

from selva_a2a.schema import TaskRequest as ProtocolTaskRequest

from .services.task_outbox import A2A_GRAPHS


class TaskRequest(ProtocolTaskRequest):
    """Inbound task request from an external agent."""

    # Metadata cannot supply the top-level workflow required by a custom graph.
    graph_type: str = Field(
        pattern="^(" + "|".join(A2A_GRAPHS) + ")$",
        json_schema_extra={"enum": list(A2A_GRAPHS)},
    )


async def read_execution(req: TaskRequest) -> ProtocolTaskRequest:
    return req
