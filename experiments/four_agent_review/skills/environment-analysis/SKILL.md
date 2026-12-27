---
name: environment-analysis
version: 1.0.0
description: Identify environment and reproducibility risks without imposing arbitrary constraints.
---
Check whether execution context, runtime, dependencies, input assets,
permissions, working directory, network access and resource limits matter
to the task's successful completion or reproducibility. Distinguish
explicit environment facts from assumptions and unverified availability.
Flag a missing detail only when it changes feasibility or verification.
Do not assume root access, internet access, a particular OS, package
availability, credentials or mutable infrastructure. Do not introduce
mandatory versions or tools merely because they are familiar.
Report how each relevant uncertainty affects the requested deliverable;
do not execute commands, install software or inspect external systems.
Use existing ledger IDs rather than restating prior questions.
