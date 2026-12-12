"""Download native CONUS FluxSat v2.2 subsets and write annual NetCDF files.
"""

import calendar
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time

import netCDF4 as nc
import numpy as np
import requests
import xarray as xr


COLLECTION = "C3464727944-GES_DISC"
DOI = "10.5067/MEASURES/FLUXSAT/FLUXSATMGPP_L3_DAILY_P05DEG.2.2"
BOUNDS = {"lat": (24, 50), "lon": (-125, -66)}
SCIENCE = ("GPP", "GPP_uncertainty", "BRDF_Quality")


@contextmanager
def new_file(path):
    with TemporaryDirectory(dir=path.parent) as directory:
        temporary = Path(directory) / path.name
        yield temporary
        try:
            os.link(temporary, path)
        except FileExistsError:
            pass


def discover(session, years):
    temporal = f"{years.start:04d}-01-01T00:00:00Z,{years.stop - 1:04d}-12-31T23:59:59Z"
    response = session.get(
        "https://cmr.earthdata.nasa.gov/search/granules.json",
        params={"collection_concept_id": COLLECTION, "page_size": 1000,
                "sort_key": "start_date", "temporal": temporal},
        timeout=60,
    )
    response.raise_for_status()
    records = {}
    for entry in response.json()["feed"]["entry"]:
        month = entry["time_start"][:7].replace("-", "")
        urls = [link["href"] for link in entry["links"]
                if "opendap.earthdata.nasa.gov/collections/" in link["href"]]
        if month in records or not urls:
            raise RuntimeError(f"Expected one FluxSat granule with an OPeNDAP link for {month}")
        records[month] = dict(month=month, source=entry["producer_granule_id"], url=urls[0], granule_id=entry["id"], source_size_mb=entry.get("granule_size"))

    expected = [f"{year}{month:02d}" for year in years for month in range(1, 13)]
    if sorted(records) != expected:
        raise RuntimeError(f"NASA catalog does not match the requested coverage for {years.start}–{years.stop - 1}")
    return [records[month] for month in expected]


def dap4_url(url):
    base, _, projection = url.partition("?")
    return base.replace(".nc4", ".dap.nc4") + "?dap4.ce=" + projection.replace(",", ";")


def sync_file(file):
    os.fsync(file.fileno())
    if hasattr(os, "posix_fadvise"):
        os.posix_fadvise(file.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)


def fetch(session, url, path, limit=350_000_000):
    if os.path.lexists(path):
        with nc.Dataset(path) as existing:
            bounds = existing.variables.get("time_bnds")
            return dap4_url(url) if bounds is not None and bounds.dtype == np.dtype("int64") else url

    for attempt in range(6):
        try:
            with session.get(url, stream=True, timeout=(30, 240)) as response:
                # DAP2 cannot represent the int64 time bounds in some months.
                if response.status_code == 400 and ".dap.nc4" not in url:
                    url = dap4_url(url)
                    print("Retrying with DAP4", path.name, flush=True)
                    continue
                if response.status_code != 200:
                    raise RuntimeError(f"Subset HTTP status {response.status_code}")
                if "netcdf" not in response.headers.get("content-type", "").lower():
                    raise RuntimeError("Response is not NetCDF")
                if int(response.headers.get("content-length", 0)) > limit:
                    raise RuntimeError("Response exceeds the subset byte limit")
                with new_file(path) as partial, partial.open("wb") as file:
                    for chunk in response.iter_content(1024 * 1024):
                        if file.tell() + len(chunk) > limit:
                            raise RuntimeError("Response exceeds the subset byte limit")
                        file.write(chunk)
                    file.flush()
                    sync_file(file)
            return url
        except (requests.RequestException, RuntimeError) as error:
            reason = str(error) if isinstance(error, RuntimeError) else type(error).__name__
            print(f"{path.name} attempt {attempt + 1} failed: {reason}", flush=True)
            if attempt < 5:
                time.sleep(min(30, 5 * 2**attempt))
    raise RuntimeError(f"Server-side subset failed for {path.name}")


def subset_constraint(session, first, raw):
    coordinates = raw / f"test_coordinates_{first['month']}.nc"
    fetch(session, first["url"] + ".nc4?lat,lon,time", coordinates, limit=200_000)
    slices = {}
    with xr.open_dataset(coordinates) as data:
        for name, (low, high) in BOUNDS.items():
            values = data[name].values
            indices = np.flatnonzero((values >= low) & (values <= high))
            assert len(indices) and np.all(np.diff(indices) == 1)
            slices[name] = f"[{indices[0]}:1:{indices[-1]}]"
    lat, lon = slices["lat"], slices["lon"]
    return ",".join([f"lat{lat}", f"lon{lon}", "time", "time_bnds", "crs"]
                    + [f"{name}[0:1:LAST]{lat}{lon}" for name in SCIENCE])


def download_month(session, record, constraint, raw):
    month = record["month"]
    year, number = int(month[:4]), int(month[4:])
    days = calendar.monthrange(year, number)[1]
    path = raw / f"fluxsat_conus_{month}.nc"
    projection = constraint.replace("LAST", str(days - 1))
    url = fetch(session, record["url"] + ".nc4?" + projection, path)
    with xr.open_dataset(path) as data:
        assert dict(data.sizes) == dict(lat=520, lon=1180, time=days, nv=2), (month, data.sizes)
        assert set(SCIENCE).issubset(data.data_vars), month
        start = np.datetime64(f"{year}-{number:02d}-01")
        expected = start + np.arange(days).astype("timedelta64[D]")
        assert np.array_equal(data.time.values.astype("datetime64[D]"), expected), month
        for name, (low, high) in BOUNDS.items():
            assert float(data[name].min()) >= low and float(data[name].max()) <= high, month
            assert np.allclose(np.abs(np.diff(data[name])), 0.05, atol=1e-5), month

        units = data.GPP.attrs.get("units")
        normalization = "None"
        if units is None:
            assert month in ("202510", "202511", "202512") and np.isnan(data.GPP.encoding["_FillValue"]), month
            normalization = "Units inherited from verified v2.2 schema; -9999 and NaN treated as missing in annual output"
        else:
            assert units == "g m-2 d-1", month
        report = dict(
            file=str(path), size_bytes=path.stat().st_size, dimensions=dict(data.sizes),
            metadata_normalization=normalization,
            variables={name: dict(data[name].attrs, missing_value=str(data[name].encoding.get("_FillValue")))
                       for name in data.data_vars},
            coordinates={name: dict(first=str(data[name].values[0]), last=str(data[name].values[-1]),
                                    units=data[name].attrs.get("units", data[name].encoding.get("units")))
                         for name in ("time", "lat", "lon")},
        )
    manifest = dict(record, subset_url=url, constraint=url.split("?", 1)[1], report=report)
    write_report(path.with_suffix(".json"), manifest)
    print(month, report["dimensions"], report["size_bytes"], flush=True)
    return report


def write_report(path, report):
    if not os.path.lexists(path):
        with new_file(path) as temporary:
            temporary.write_text(json.dumps(report, indent=2, default=lambda value: value.tolist()
                                            if isinstance(value, np.ndarray) else str(value)))


def write_year(year, raw, processed):
    paths = [raw / f"fluxsat_conus_{year}{month:02d}.nc" for month in range(1, 13)]
    expected_days = 366 if calendar.isleap(year) else 365
    target = processed / f"fluxsat_gpp_{year}.nc"
    if os.path.lexists(target):
        with xr.open_dataset(target) as data:
            assert data.sizes["time"] == expected_days, target
            assert data.sizes["lat"] == 520 and data.sizes["lon"] == 1180, target
        return

    with new_file(target) as partial:
        package_year(year, paths, target, partial, expected_days)


def package_year(year, paths, target, partial, expected_days):
    with nc.Dataset(paths[0]) as source, nc.Dataset(partial, "w", format="NETCDF4") as output:
        for name in ("time", "lat", "lon", "nv"):
            output.createDimension(name, None if name == "time" else len(source.dimensions[name]))
        output.setncatts({name: source.getncattr(name) for name in source.ncattrs()
                          if not name.startswith("build_dmrpp") and name != "history_json"})
        output.setncatts(dict(
            title=f"FluxSat v2.2 daily CONUS GPP, {year}", IdentifierProductDOI=DOI,
            subset_bbox="-125,24,-66,50", WesternmostLongitude=-125., EasternmostLongitude=-66.,
            SouthernmostLatitude=24., NorthernmostLatitude=50.,
            RangeBeginningDate=f"{year}-01-01", RangeEndingDate=f"{year}-12-31",
            GranuleID=target.name, source_granules=";".join(path.name for path in paths),
            missing_value_normalization=("GPP and uncertainty: source -9999 and NaN mapped to annual -9999 fill; "
                                         "late-2025 missing units inherited from verified v2.2 schema"),
            history=source.getncattr("history") + "\n" + datetime.now(timezone.utc).isoformat()
            + ": OPeNDAP native-grid CONUS subset; annual concatenation, no interpolation or regridding.",
        ))
        for name in ("time", "lat", "lon", "time_bnds", "crs", *SCIENCE):
            variable = source[name]
            attributes = {key: variable.getncattr(key) for key in variable.ncattrs()}
            options = {"fill_value": attributes.pop("_FillValue")} if "_FillValue" in attributes else {}
            if name in SCIENCE:
                options.update(zlib=True, complevel=4, shuffle=True, chunksizes=(1, 130, 295))
            copy = output.createVariable(name, variable.dtype, variable.dimensions, **options)
            copy.setncatts(attributes)
            if "time" not in variable.dimensions:
                copy[...] = variable[...]

        time_axis = output["time"]
        output["time_bnds"].units = time_axis.units
        output["time_bnds"].calendar = time_axis.calendar
        offset = 0
        for path in paths:
            with nc.Dataset(path) as month:
                for axis in BOUNDS:
                    assert np.array_equal(month[axis][:], output[axis][:]), path
                for name in ("time", "time_bnds"):
                    variable = month[name]
                    dates = nc.num2date(variable[:], getattr(variable, "units", month["time"].units),
                                        getattr(variable, "calendar", month["time"].calendar))
                    output[name][offset:offset + len(dates)] = nc.date2num(dates, time_axis.units, time_axis.calendar)
                # Read and write one day of science data at a time.
                for day in range(len(month.dimensions["time"])):
                    for name in SCIENCE:
                        values = month[name][day]
                        if name in ("GPP", "GPP_uncertainty"):
                            values = np.ma.masked_invalid(np.ma.masked_equal(values, -9999.))
                        output[name][offset] = values
                    offset += 1
        assert offset == expected_days

    with xr.open_dataset(partial) as data:
        dates = data.time.values.astype("datetime64[D]")
        assert len(dates) == expected_days and np.all(np.diff(dates) == np.timedelta64(1, "D"))
    with partial.open("rb") as file:
        sync_file(file)


def main():
    config = json.loads(Path(__file__).with_name("config.json").read_text())
    start_year, end_year = config["start_year"], config["end_year"]
    clim_start, clim_end = config["clim_start_year"], config["clim_end_year"]
    for first, last in [(start_year, end_year), (clim_start, clim_end)]:
        if type(first) is not int or type(last) is not int or not 2000 < first <= last:
            raise ValueError("Each period requires whole years with 2000 < start <= end")
    download_years = range(min(start_year, clim_start), max(end_year, clim_end) + 1)

    root = Path(os.path.expandvars(config["ROOT"])).expanduser() / "fluxsat"
    token = os.environ.get("EARTHDATA_TOKEN")
    if not token:
        raise SystemExit("EARTHDATA_TOKEN is missing or empty")

    raw, processed = root / "raw", root / "processed"
    raw.mkdir(parents=True, exist_ok=True)
    with requests.Session() as session:
        session.trust_env = False
        session.headers["Authorization"] = "Bearer " + token
        first, *remaining = discover(session, download_years)
        constraint = subset_constraint(session, first, raw)
        report = download_month(session, first, constraint, raw)
        write_report(raw / f"test_report_{first['month']}.json", report)
        for record in remaining:
            download_month(session, record, constraint, raw)

    nc.set_chunk_cache(size=4 * 1024**2, nelems=1009, preemption=0.75)
    processed.mkdir(parents=True, exist_ok=True)
    for year in download_years:
        write_year(year, raw, processed)


if __name__ == "__main__":
    main()
