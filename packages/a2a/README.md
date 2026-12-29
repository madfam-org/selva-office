# Reading an existing A2A task

Keep the task ID returned by `POST /api/v1/a2a/tasks/send` or the initial event from `POST /api/v1/a2a/tasks/sendSubscribe`. That event acknowledges submission. Read the same task with `GET /api/v1/a2a/tasks/{task_id}`. Task routes require an authorized caller and enabled intake. Discovery alone does not grant access.

| Observation | What the caller should do |
| --- | --- |
| `pending` or `running` | Retain the ID. Follow the current task. |
| `completed`, `failed` or `cancelled` from the stored task | Record that outcome. A cancelled task stays cancelled. |
| The stream ends before a terminal event | Poll the existing ID. Do not submit the request again. |
| The lookup is unavailable or returns an invalid ID or missing record error | Check the original ID and obtain a confirmed read before treating the task as finished. |

A subscription observes at most 60 reads spaced five seconds apart. Read errors, missing observations and replies for another ID cannot finish a subscription. With no status reader the stream ends after the acknowledgement. Closing the stream never cancels the task.

For compatibility, a direct lookup for a missing record still returns the existing `failed` envelope with the error `Task not found`. Invalid identifiers keep the existing `Invalid task ID` error. These are lookup errors. A caller must distinguish them from a stored failure.

## Compatibility and rollout

1. Update typed consumers to accept `cancelled` alongside the four earlier values. Confirm that long-running clients handle an open task when the stream ends.
2. Verify the supported task kinds and access controls in the target environment. Keep intake disabled until authorized. Test the same task through the stream and a direct lookup before enabling this producer.
3. During rollback, restore the earlier producer before retiring compatible readers. Keep the original task IDs and recorded outcomes. Do not replay work.

This package change grants no new task kinds or spending authority.
