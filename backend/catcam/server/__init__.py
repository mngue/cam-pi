"""jupiter's web app: the Cat Cam UI served from the archive.

Phase 2 of making jupiter the main store
(docs/superpowers/specs/2026-10-29-jupiter-server-design.md). A second
FastAPI entry point, catcam.server.app:app, that is a valid baseUrl for the
existing frontend: recordings and media come from the archive, and the
camera-only routes are relayed to each Pi under /cameras/{id}/.

Like catcam.archive, this package never imports catcam.camera or
catcam.state; tests/test_package_boundaries.py enforces it.
"""
