FX Harvest (v1.0.0) - Exchange Rate & Gold Scraper (VCB & Eximbank)
=======================================================================

1. API Key / Configuration
   - No API key is required. FX Harvest fetches public exchange-rate and
     gold-price data directly from Vietcombank and Eximbank.
   - A template file `config.example.json` is included for reference only.

2. How to Launch
   - Windows: Double-click `Run_FX_Harvest.bat`
   - macOS:   Double-click `Run_FX_Harvest.command`
              (If macOS blocks it on first run: Right-click -> Open, or run
              `chmod +x Run_FX_Harvest.command` in Terminal.)

   The launcher automatically:
   - Creates a local `.venv` (using `uv` if installed, or `python -m venv`),
   - Installs `requests` and `openpyxl` from `requirements.txt`,
   - Starts the local server at http://127.0.0.1:8765 and opens your browser.

3. Requirements
   - Python 3.10+ installed on your machine (and `python` / `python3` in PATH).
