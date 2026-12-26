# Reflect procedure: inspect, repair, verify

Read the first failing traceback before repeating a command. Locate the relevant contract in README.md, identify the condition causing failure, make one bounded repair, then rerun the focused checks. Check defaults, explicit valid inputs and rejected inputs separately. A passing happy path does not establish edge-case correctness.
