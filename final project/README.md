# Data preparation on NCAR

Open both notebooks from this directory in NCAR JupyterHub. Select an
existing kernel that has the packages listed in `environment.yml`.
The notebooks were tested with NCAR's `npl-2025b` environment.

If you need a separate environment for the command-line scripts, run:

```bash
conda env create -f environment.yml
conda activate thirstwave-data
```

Set `ROOT` in `config.json` to the directory where you want the data. The
default uses your NCAR username from `$USER`. Configuration is read from beside
the script, so you can run it from any directory.

All years in `config.json` are inclusive integers greater than 2000.
`start_year` and `end_year` select the analysis period (currently 2001-2003).
`clim_start_year` and `clim_end_year` select the PET and GPP reference
period (currently 2001-2025). Downloads and PET alignment cover every year
from the earlier start through the later end, including any intervening years.

## 1. Download or link the input data

```bash
python download_gridmet_pet.py
```

The script links annual files from the GLADE archive into
`ROOT/gridmet/processed/`.

With `EARTHDATA_TOKEN` set in your environment, run the FluxSat download.

```bash
python download_fluxsat_gpp.py
```

The script verifies the first requested month, downloads the remaining native
CONUS subsets, and packages the daily data into annual NetCDF files. It reuses
completed files and stores monthly subsets in `ROOT/fluxsat/raw/` and annual
files in `ROOT/fluxsat/processed/`. You can run it with just this directory and
its Python environment.

## 2. Run the analysis notebook

Open [analysis.ipynb](analysis.ipynb) in Jupyter and run the cells in order.

1. Interpolate PET to the FluxSat grid with xarray and match calendar dates.
   The values and missing-data locations matched the old interpolation exactly
   for 2001–2002. Other inputs can differ in rounding or in how missing corners
   are handled at exact grid points.
2. Calculate the daily PET P90 at each grid cell by pooling the 15-day window
   across the reference years. Calculate the daily mean GPP using the same windows.
3. Mark thirstwaves where PET is strictly above P90 for at least three
   consecutive days. Event IDs continue across years and missing days break runs.

Aligned PET goes in `ROOT/analysis/aligned_pet/`. Under
`ROOT/analysis/`, the example settings produce:

- `climatology/2001-2025/pet_p90.nc`
- `climatology/2001-2025/gpp_climatology.nc`
- `2001-2003/clim_2001-2025/thirstwave_events.nc`

The PET P90 file contains all 365 calendar-day labels. With the file open
as `clim`, select April-September using
`clim.where((clim.month >= 4) & (clim.month <= 9), drop=True)`.
Climatology windows include only dates inside the reference period. Events
are detected continuously within the analysis period, with runs at its
boundaries limited to observed analysis days.

The notebook writes directly to each output file and skips files that already exist.
If a run stops during a write, remove that incomplete file before rerunning.
The response notebook selects April-September starts for the summary map and TabK input.

## 3. Build the GPP response table

Run [gpp_response.ipynb](gpp_response.ipynb) after creating the mean GPP
climatology and the event file in `analysis.ipynb`. The response notebook uses the configured years and `gpp_clim` from
`ROOT/analysis/climatology/CLIMSTART-CLIMEND/gpp_climatology.nc`.
It stores GPP percent anomalies in `gpp_percent_anomalies/` beside the event file.
The `gpp_percentage_point_response/` table holds the 14-day pre-event mean percent
anomaly and each post-event day's difference from it. The TabK cell samples
April-September onsets with complete 30-day responses. The mean-response map
averages the available days per event, then the events at each grid cell, and
saves a PNG in `figures/`. The notebook prepares the feature matrix. Running
the pretrained model itself requires the separate [TabK package](https://github.com/mrbakhtyari/TabK).

The notebook reads and writes Parquet with pandas, using the PyArrow backend from the environment. For an existing environment, run
`conda env update -f environment.yml`.

## 4. Estimate the number of regimes with TabK

Run the TabK input cell in `gpp_response.ipynb` to save `tabk_input.csv` in
the configured analysis folder. With [uv](https://docs.astral.sh/uv/) installed,
run this from the project directory using the path printed by the notebook.

```bash
uv run --no-sources run_tabk.py /path/to/tabk_input.csv
```

Allow access to the package indexes and Hugging Face on the first run.
The script prints the predicted count and saves `tabk_output.csv` next to
the input. Reopen the results cell to see the full probability distribution.
