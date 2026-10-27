"""The recordings archive that runs on jupiter.

Pulls each camera node's recordings over the node's existing HTTP API into a
local store and index, so clips outlive a Pi's own disk cleanup. Phase 1 of
making jupiter the main store (docs/superpowers/specs/2026-10-27-jupiter-main-store-design.md).

This package is the only part of catcam that runs on jupiter in phase 1. It
must not import catcam.camera or catcam.state, which drag in picamera2 and the
camera state machine; tests/test_package_boundaries.py enforces that.
"""
