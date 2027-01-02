# Reflect procedure: test both the security boundary and valid behavior

Read the path contract, identify the trust boundary, and check normalization before comparing containment. Verify escaping and absolute inputs, links crossing the root, valid nested paths and new files. Keep the patch in the implementation and rerun checks after the last change. Passing only attack cases is insufficient if legitimate paths stop working.
