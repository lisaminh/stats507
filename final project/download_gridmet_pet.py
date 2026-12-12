import json
import os
from pathlib import Path

config = json.loads(Path(__file__).with_name("config.json").read_text())
start_year, end_year = config["start_year"], config["end_year"]
clim_start, clim_end = config["clim_start_year"], config["clim_end_year"]
for first, last in [(start_year, end_year), (clim_start, clim_end)]:
    if type(first) is not int or type(last) is not int or not 2000 < first <= last:
        raise ValueError("Each period requires whole years with 2000 < start <= end")
download_years = range(min(start_year, clim_start), max(end_year, clim_end) + 1)

ROOT = Path(os.path.expandvars(config["ROOT"])).expanduser()
SOURCE = Path(config["GRIDMET_SOURCE"])
PROCESSED = ROOT / "gridmet" / "processed"

PROCESSED.mkdir(parents=True, exist_ok=True)

for year in download_years:
    source = SOURCE / f"pet_{year}.nc"
    output = PROCESSED / f"gridmet_pet_{year}.nc"

    if output.exists() or output.is_symlink():
        continue

    if not source.is_file():
        raise TypeError(f"gridMET archive file not found: {source}")
    try:
        output.symlink_to(source)
    except FileExistsError:
        continue
    print(output)
