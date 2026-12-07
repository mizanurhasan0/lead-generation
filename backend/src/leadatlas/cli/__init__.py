"""Typer command-line interface; thin, no business logic (07-export-cli.md Part B).

Public API: ``app`` and ``build_app`` (``leadatlas.cli.main``), ``CliRuntime``, ``CliFactories``
and the port protocols in ``leadatlas.cli.runtime``. The CLI imports ``domain`` and ``export``;
everything else arrives through ``CliFactories`` (see ``leadatlas.cli.wiring``).
"""
