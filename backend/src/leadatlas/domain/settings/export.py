"""Export and CLI settings (01-contracts.md section 7.7, 07-export-cli.md section 19)."""

from pathlib import Path

from pydantic import BaseModel, PositiveFloat, PositiveInt


class ExportSettings(BaseModel):
    """Tunables of the ``export`` and ``cli`` modules."""

    export_dir: Path = Path("data/exports")
    export_ttl_s: PositiveInt = 604_800
    export_batch_rows: PositiveInt = 500
    export_csv_excel_text: bool = True
    cli_embedded_worker: bool = True
    cli_progress_interval_s: PositiveFloat = 1.0
