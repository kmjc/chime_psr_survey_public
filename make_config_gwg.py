from presto_without_presto import sigproc
from sigproc_utils import get_fmin_fmax_invert
import argparse
import yaml
from math import ceil
from matplotlib import pyplot as plt
from chunk_dedisperse import get_maxDT_DM, get_fs
import numpy as np
import sys, os
import math

from presto_without_presto.ddplan_rejig import (
    observation,
    dm_steps, 
    ddplan,
)

from utils import get_good_flo_fhi

def estimate_size_brute_force_dedisp(gulp, nchans, maxDT, nbytes_dtype=4, verbose=True):
    gulp_size = gulp*nchans
    out_arr_size = (gulp+maxDT)*nchans
    approx_size = (gulp_size+out_arr_size)*nbytes_dtype
    if verbose:
        print(f"Approx size: {approx_size/1E9} GB")
    return approx_size

def get_good_starting_gulp_bf(rfi_blocks, spectra_per_subint, nsamples, nchans, maxDT, nbytes_dtype=4, mem=4E9, buffer=2):
    """Don't go over mem/buffer in estimated size"""
    trial_gulps_rfi_blocks = np.arange(ceil(nsamples/rfi_blocks/spectra_per_subint))
    trial_gulps = trial_gulps_rfi_blocks*rfi_blocks*spectra_per_subint
    for i, gulp in enumerate(trial_gulps):
        mem_try = estimate_size_brute_force_dedisp(gulp, nchans, maxDT, nbytes_dtype=nbytes_dtype, verbose=False)
        if mem_try > mem/buffer:
            break
    if i == 0:
        print(f"First trial gulp ({gulp}, {trial_gulps_rfi_blocks[0]} rfi_blocks) exceeded memory limit of {mem}*{buffer} = {mem*buffer}")
        mem_try = estimate_size_brute_force_dedisp(gulp, nchans, maxDT, nbytes_dtype=nbytes_dtype, verbose=True)
        raise RuntimeError("No compatible gulp found")
    else:
        mem_try = estimate_size_brute_force_dedisp(trial_gulps[i-1], nchans, maxDT, nbytes_dtype=nbytes_dtype, verbose=True)
        gulp = trial_gulps[i-1]
        print(f"Selected gulp of {gulp} ({trial_gulps_rfi_blocks[i-1]} rfi_blocks)")
        print(f"Would process this file in {nsamples/gulp} gulps")
        return int(gulp)
    
def estimate_size_fdmt(fdmt_gulp, nchans, fdmt, nbytes_dtype=4, attempt=False, verbose=True):
    numRowsA = (fdmt.subDT(fdmt.fs)).sum()
    numRowsB = (fdmt.subDT(fdmt.fs[::2], fdmt.fs[2] - fdmt.fs[0])).sum()
    size_A = numRowsA*fdmt_gulp
    size_B = numRowsB*fdmt_gulp
    size_I = nchans*fdmt_gulp
    approx_size = (size_A+size_B+size_I)*nbytes_dtype
    if verbose:
        print(f"Approx size: {approx_size/1E9} GB")
    if not attempt:
        return approx_size
    else:
        I = np.empty((nchans, fdmt_gulp), dtype=np.float32)
        fdmt.prep(I.shape[1], dtype=I.dtype)
        nbytes_fdmt = sys.getsizeof(fdmt.A) + sys.getsizeof(fdmt.B) + sys.getsizeof(I)
        return nbytes_fdmt
    
def get_good_starting_gulp_fdmt(fdmt, nchans, nsamples, mem=4E9, buffer=1.8, nbytes_dtype=4):
    """Suggest good fdmt gulp (trials are 10,000 apart)
    Will suggest gulps where the estimatated memory is < mem/buffer"""
    trial_gulps_blocks = np.arange(math.ceil(nsamples/10000))
    trial_gulps = trial_gulps_blocks*10000
    for i, gulp in enumerate(trial_gulps):
        mem_try = estimate_size_fdmt(gulp, nchans, fdmt, nbytes_dtype=nbytes_dtype, verbose=False)
        if mem_try > mem/buffer:
            break
    if i == 0:
        print(f"First trial gulp ({gulp}) exceeded memory limit of {mem}/{buffer} = {mem/buffer}")
        mem_try = estimate_size_fdmt(gulp, nchans, fdmt, nbytes_dtype=nbytes_dtype, verbose=True)
        raise RuntimeError("No compatible gulp found")
    else:
        mem_try = estimate_size_fdmt(trial_gulps[i-1], nchans, fdmt, nbytes_dtype=nbytes_dtype, verbose=True)
        gulp = trial_gulps[i-1]
        print(f"Selected gulp of {gulp}")
        print(f"Would process this file in {nsamples/gulp} gulps")
        return int(gulp)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Populate config file for GWG runs",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )

    parser.add_argument(
        "fname", 
        type=str, 
        help="Typical filterbank file"
    )

    parser.add_argument(
        "cdm",
        type=float,
        help="Coherent DM used when recording data"
    )

    parser.add_argument(
        "--dm_range",
        type=float,
        default=10,
        help="Search DMs +-<dm_range> around the coherent DM"
    )

    parser.add_argument(
        "--min_bins",
        default=24,
        type=int,
        help="Minimum number of bins in a candidate (sets lowest period for fft search)"
    )

    parser.add_argument(
        "--max_period",
        default=15,
        type=float,
        help="Maximum period (in seconds) for fft search"
    )

    parser.add_argument(
        "-config",
        "--configfn",
        type=str,
        default=os.path.join(
            os.path.dirname(os.path.realpath(__file__)), "psr_survey_config.yaml"
        ),
        help="Template survey yaml file (most things lilke environments etc will be taken from this and can be changes by hand if desired)",
    )

    parser.add_argument(
        "-o",
        "--outfilename",
        default="psr_survey_config.yaml",
        type=str,
        help="Where to write the resulting config yaml file",
    )

    parser.add_argument(
        "--mem",
        default=4,
        type=float,
        help="Desired RAM limitation for dedisp (GB)",
    )

    args = parser.parse_args()

    spectra_per_subint = 2400

    # get config
    if not os.path.exists(args.configfn):
        raise AttributeError(f"Configuration file {args.configfn} does not exist")
    with open(args.configfn) as f:
        config = yaml.safe_load(f)

    # this is horrifyingly clunky, but since it's not an env, need to grab fdmt path from config and import it
    try:
        sys.path.append(config['fdmt_fir'])
        from fdmt.cpu_fdmt import FDMT
    except Exception as e:
        print("Problem importing FDMT")
        raise RuntimeError(e)    

    # remove some stuff we don't care about
    for ky in ["mjd_index", "minsize"]:
        if ky in config.keys():
            _tmp = config.pop(ky)
    config["project_name"] = "GWG"    

    # delete existing dedisp plans
    tmp_time = config["dedisp_plan"][config["coherent_dms"][0]][0]["time"]
    for cdm in config["coherent_dms"]:
        _tmp = config["dedisp_plan"].pop(cdm)
    # set cdm
    config["coherent_dms"] = [args.cdm]

    header, hdrlen = sigproc.read_header(args.fname)
    nsamples = int(sigproc.samples_per_file(args.fname, header, hdrlen))
    tsamp = header["tsamp"]
    fmin, fmax, invertband = get_fmin_fmax_invert(header)
    nchans = header["nchans"]

    # pick blocks for rfifind
    t_rfi = 1.5
    rfi_blocks = int(ceil(t_rfi/(tsamp*spectra_per_subint)))
    config["rfifind"]["blocks"] = rfi_blocks
    print(f"Aiming for rfifind blocks of ~1.5 seconds. Using {rfi_blocks} ({rfi_blocks*tsamp*spectra_per_subint}s)")

    # Dedispersion plan
    # NB for anything vaguely complicated this will not work

    fctr = (fmin+fmax)/2
    bw = fmax-fmin
    obs = observation(tsamp, fctr, bw, nchans, args.cdm)

    fig, ax = plt.subplots(figsize=(12,10)) 
    start_ddplan = ddplan(dm_steps(
            max(0, args.cdm - args.dm_range), 
            args.cdm + args.dm_range, 
            obs, 
            cohdm=args.cdm,
            numsub=0,
            ok_smearing=0, 
            blocklen=spectra_per_subint,
            ax=ax,
            include_scattering=False
        ))
    
    print(f"DDplan:")
    print(start_ddplan)
    
    if len(start_ddplan.methods)>1:
        raise RuntimeError(f"Haven't coded for more than one ddplan. Have {len(start_ddplan.methods)}")
    
    dm_range = start_ddplan.methods[0].hiDM - start_ddplan.methods[0].loDM

    fs = get_fs(fmin, fmax, nchans, type="center", invertband=True)
    outDM_bf, outmaxDT_bf, max_delay_s = get_maxDT_DM(start_ddplan.methods[0].loDM, None, tsamp, fs)
    bf_gulp = get_good_starting_gulp_bf(rfi_blocks, spectra_per_subint, nsamples, nchans, outmaxDT_bf, mem=args.mem*1E9)

    outDM, outmaxDT, max_delay_s = get_maxDT_DM(dm_range, None, tsamp, fs)
    fdmt = FDMT(fmin=fmin, fmax=fmax, nchan=nchans, maxDT=outmaxDT)
    fdmt_gulp = get_good_starting_gulp_fdmt(fdmt, nchans, nsamples, mem=args.mem*1E9)

    config["dedisp_plan"]["brute_force_gulp"] = bf_gulp
    config["dedisp_plan"][args.cdm] = [{
        "time": tmp_time,
        "memory": f"{args.mem*1000}M",
        "plans": [[
        start_ddplan.methods[0].loDM, 
        start_ddplan.methods[0].downsamp, 
        dm_range,
        start_ddplan.methods[0].dDM,
        fdmt_gulp,
        ]]
    }]

    # adjust flo and fhi for accelsearch
    accelsearches = [] 
    print("Configuring accelsearch")
    for accelsearch in config["fft"]["accelsearch"]:
        print(f"Adapting {accelsearch} search for tsamp {tsamp} s")
        numharm = accelsearch.get("numharm", 8)
        zmax = accelsearch.get("zmax", 200)
        flofhidict = get_good_flo_fhi(numharm, tsamp, min_bins=args.min_bins, max_p=args.max_period)
        new_accel_dict = {"zmax": zmax, "numharm": numharm, **flofhidict}
        print(f"New search parameters: {new_accel_dict}")
        accelsearches.append(new_accel_dict)
    config["fft"]["accelsearch"] = accelsearches

    # adjust some other parameters to reflect this too
    print("Adjusting sifting parameters to reflect these changes")
    config["sift_fft"]["sift_options"]["long_period"] = args.max_period
    config["sift_fft"]["sift_options"]["short_period"] = args.min_bins*tsamp

    with open(args.outfilename, "w") as fout:
        yaml.safe_dump(config, fout, sort_keys=False)
