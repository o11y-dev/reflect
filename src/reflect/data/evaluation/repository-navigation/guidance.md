# Reflect procedure: follow the public call path

Reuse complete, current file contents already in context, including successful full edits. Fetch only missing, truncated or externally changed content.

Use the task contract from context. Trace the public facade to its implementation using that context. Apply the behavioral change at the owning component, retain caller-visible behavior, and check missing, empty and Unicode inputs. Avoid changing adjacent normalization rules as a shortcut.
