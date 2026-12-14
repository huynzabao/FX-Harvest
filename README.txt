FX Harvest (v1.0.0) - Exchange Rate & Gold Scraper (VCB & Eximbank)
=======================================================================

1. Quick Start (Windows Standalone Package)
   - Download `FX-Harvest-v1.0.0-Windows.zip` from GitHub Releases.
   - Extract the entire ZIP archive to a folder (do not run from inside
     the ZIP preview).
   - Double-click `Run_FX_Harvest.bat` — no Python installation required.
   - The bundled Python 3.12 runtime starts the local server at
     http://127.0.0.1:8765 and opens your default browser automatically.

2. Running from Source (macOS / Linux / Dev)
   - macOS: Double-click `fx_app/run.command`
   - Or run: `python3 fx_app/server.py` (requires `requests`, `openpyxl`)

3. API Key / Configuration
   - No API key is required. FX Harvest fetches public exchange-rate and
     gold-price data directly from Vietcombank and Eximbank.
   - `config.example.json` is included as a placeholder template only.
