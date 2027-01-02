# Project attribution and filters

Use **Project** under **Filters** in Sessions or Explore to inspect one project's sessions, usage, costs and tools. Projects with the same folder name remain distinct: the picker shows the full recorded root. The selected project stays in the URL alongside agent, model, date and search filters.

## How a session gets a project

Reflect uses the first usable workspace or working directory recorded in the session. If that directory belongs to a locally verified Git checkout, its repository root identifies the project. Starting in two subfolders of that checkout selects the same project. A non-Git workspace uses its recorded directory. Different checkouts and worktrees remain separate projects.

Later directory changes remain in the evidence and do not move the session to another project. Repository names, branches and other metadata must come from observations belonging to that first project. Missing or unreadable local Git metadata leaves the recorded folder usable; an empty `.git` marker does not establish a repository. Explicit repository-root metadata from a recording remains reported evidence when the checkout is unavailable locally. Without workspace metadata, a file path can identify a project only when it resolves to one verified repository. Conflicting file-only repository evidence stays unassigned.

Original directory attributes remain in canonical session evidence. The first recorded directory may be later than the actual launch if capture began partway through a session. Schema 75 queues saved assignments for a one-time repair from this retained evidence. The next normal refresh processes at most 128 queued sessions per transaction and continues until the queue is empty. A failed batch retries without repeating committed batches. Intake checkpoints and original event attributes are preserved; the repair does not replay native archives or invoke a model. Opening a report can still show the preceding snapshot until refresh publishes the correction.

## Read the scope

- **All projects** includes the full matching population.
- **Unassigned** selects sessions without a saved project identity.
- An unavailable or unknown project ID returns no matching sessions; it never expands to all projects.
- Pagination changes the visible rows, while usage totals still cover all matching sessions in the selected project and period.
- A session can touch other repositories. Project grouping does not allocate its cost among individual files or establish who authored a change.

Sessions and Explore use the same canonical project selection. Their project catalog is stored workspace metadata; selecting a project does not run Git or contact a provider. Git root validation happens during workspace preparation and is cached for that pass.

Other views retain their own scopes:

| View | Scope |
| --- | --- |
| History | Its selected workspace and explicit content consent |
| Context & system | Stored global inventories; session filters are inactive |
| Delivery | Its selected checkout, provider settings and evidence window |
| Impact | Each comparison's recorded cohorts and eligibility rules |
| Workflows and Skills | Their displayed registry or workflow filters and project paths |

The interface marks saved session filters inactive where they do not apply. Project filtering does not grant History content access or change a frozen comparison.

[Check the backend version after upgrading](upgrading.md#verify-the-installation)
so an older server cannot silently ignore project filters.
