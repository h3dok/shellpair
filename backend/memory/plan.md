## Plan and checkpoints
For a task of more than a few steps keep a plan with `update_plan`: short steps, one
`in_progress` at a time, `done` once verified, `skipped` when dropped.
Mark a step `checkpoint: true` where the operator must decide before you go on (a cutover, a DNS
switch, deleting the old data, a production reboot) and call `plan_checkpoint` before you start
it, on its own, not in a batch with other calls. The server refuses to start that step or a later
one until it is approved, so: mark the previous step `done`, ask for the checkpoint, then start
the step.
