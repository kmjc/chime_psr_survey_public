# What do all the scripts do?
You may have noticed that if you just want to run the pipeline, the only scripts you need to interact with are 
- the survey configuration file
- the riptide configuration file
- `pipeline.py`
- `make_ffa_followup_candfile.py`
- `ffa_fold.py`

If you want to change things, do some deeper troubleshooting, or dive into the logic, here's some more information.

`<x>_bash_maker.py` makes the bash files for `<x>` stage, to be submitted to slurm.

`droptot_downsample_rfifind_onefile_bash_maker.py` corresponds to the preprocessing stage.
`finish_bash_maker.py` covers both `finish1` and `finish2`

`finish1` runs `finish_up.py`
`finish2` runs `finish_up_tar_more.py`

## Setup scripts
`setup_fft_farm.py` 

`ffa_setup.py`. Renaming this to `unpack_ffa_bash_maker.py` would be appropriate; it does the prep work for the `unpack_ffa` and `ffa` stages. It makes some directories, selects which DM trials to search and which `dar` they are in, and writes the `unpack_ffa` bash script.

`make_config_gwg.py`
This script makes a configuration file to use with a GWG (Galactic Sources Working Group) followup observation. This is where you have a filterbank file which has been coherently dedispersed to the candidate DM, and you want to search `+-<dm_range>` around that DM. It's not designed for a large DM range, the point is that you already know the approximate DM.

It takes the format from a pre-existing configuration file (e.g. from a survey), a "typical" filterbank file, and some basic info about the search (use `-h` for options).
It will make the ddplan, then adjust the accelsearch and sifting parameters based on options you pass in.

It needs to be run with the `FDMT` environment
`source`d since it uses that to get an estimate of the memory requirements for the dedispersion stage.

## Utility/random scripts
`utils.py` contains utilities which get used in multiple places. It's mostly functions which write slurm preamble
It is worth double checking some functions do what you expect them to do with your filenames and config file:
`glob_fil_files`
`get_fil_name_without_cDM`
`get_coherent_DM_from_fil_name`


`did_farm_complete.py` - this is just a little check to see if a META farm completed. It exits with status 0 if it did, and 1 if it didn't. It exists so that I could call it from the farm's `resubmit_script.sh` script and (optionally) add an email alert if the farm did not complete.

META submits the job array to do all the actual tasks, and a `resubmit_script.sh` which triggers when the job array stops. If the farm is complete `resubmit_script.sh` submits the `final.sh` farm script. If the farm didn't complete it just exits. This meant according to `slurm`, the `resubmit_script.sh` job's status was COMPLETE regardless of whether it submitted `final.sh` or not. Thus the addition of `did_farm_complete.py` to allow for email alerts on whether the farm completed or not.

`make_metafarm_conversions.py` is a utility for debugging META farm problems.

# Stages -> scripts
This hopefully answers the question "If I want to change something in stage x, where should I look?" These are separated by repo.
For each stage there I've also included which sections apply in the configuration files and the mailcode (for use with `notify_if_fail`, `notify_if_end`, `notify_if_start` in the config)

I'm not including things in `chime_psr_survey_pipeline/utils.py` since most stages use things in that repo.

In general, if you're looking to change the commands that ran, look in `chime_psr_survey_pipeline` for a `<x>_bash_maker.py`, if you're looking to change the process itself, look in `pulsar_code_bits_and_pieces` (or other people's software like presto/rfifind/fdmt/riptide).

## `preprocess` 
### mailcode
`droptot_downsamp`
### chime_psr_survey_pipeline
`droptot_downsample_rfifind_onefile_bash_maker.py` makes the bash scripts submitted to slurm
`get_bad_channel_from_fil` is used from `bad_channels.py` to get some `ignorechans` (this is combined with the dead-node channel list)
### pulsar_code_bits_and_pieces
`fix_dropped_packets_nopresto.py` - finds dips from dropped packets and replaces them, records some statistics, makes tscrunched filterbank files.
`rfi_pipeline.py` - runs the rfi pipeline using stats from the above and rfifind.
### config
`droptot_downsamp` - overall job parameters
`rfi_pipeline` - `rfi_pipeline.py` parameters
`rfifind` - rfifind parameters

There is also some dependence on whether the dedispersion method is `pulsarx` or `sift_fft: fold_options: pulsarx_fold` is `True`.
If either of those apply, a filterbank file with the mask applied is produced for use with PulsarX. This is done by using `chunk_dedisperse.py` (`pulsar_code_bits_and_pieces`) with a DM of 0. It also adds 30min to the time set in `droptot_downsamp`.

## `dedisp`
### mailcode
`fdmt_dedisp` (yes, even if you select `pyfdmt` or `pulsarx` dedispersion)
### chime_psr_survey_pipeline
`fdmt_dedisp_bash_maker.py`
### pulsar_code_bits_and_pieces
`get_common_N.py` 
`chunk_dedisperse.py` - does the brute force dedispersion, writes a new filterbank file.

If using fdmt:
`chunk_fdmt_fb2bin.py`
If using pyfdmt:
`chunk_pyfdmt_fb2bin.py`
### config
`dedisp_plan`
`dedisp_method`
If using pulsarx:
`pulsarx`

## `bin2datinf`
(This doesn't run if you're using pulsarx dedispersion)
### mailcode
`bin2datinf` 
### chime_psr_survey_pipeline
`bin2datinf_bash_maker.py`
### pulsar_code_bits_and_pieces
`bin_to_datinf.py`
### config
`bin2datinf`

## `fft`
### mailcode
`fft_setup`
`fft` for the farm itself (it's attached to `resubmit_script.sh` so it tells you when the resubmit script starts/fails/ends. This means when you get the notification that it's completed, `final.sh` could still be in the slurm queue, not having set off the next stages of the pipeline.)
### chime_psr_survey_pipeline
`setup_fft_farm.py` - sets up the META farm to run accelsearch. It writes all the commands to the `table.dat` file, writes the `final.sh` script to run after the farm is comlete, etc, etc. If you want to change anything about how the farm runs (other than time/memory/number of jobs), or fft search commands, this is where to look.
### config
`fft`

## `sifting`
### mailcode
`sifting` 
### chime_psr_survey_pipeline
`sifting_bash_maker.py` - writes the bash script
`sift_farm.py` - contains the sifting logic about which candidates to fold. Because of bad code structure design it is also where the prepfold/pulsarx folding commands and bash scripts are created.
### pulsar_code_bits_and_pieces
`presto_without_presto/sifting_edits/sifting_DMprec_consolidatedcands.py`
### config
`sift_fft`

## `folding` and `folding_pulsarx`
### mailcode
`fold` 
### chime_psr_survey_pipeline
`sift_farm.py`
### config
`sift_fft:fold_options`
`pulsarx_fold`
`fold`

## `unpack_ffa`
Obvously look at the riptide config file too!
### mailcode
`unpack_ffa` 
### chime_psr_survey_pipeline
`ffa_setup.py` - selects which DM trials to search, creates commands to unpack them.
### config
`ffa_setup`

## `ffa`
Obvously look at the riptide config file too!
### mailcode
`ffa` 
### chime_psr_survey_pipeline
`ffa_setup.py` - selects which DM trials to search, creates commands to unpack them.
`ffa_bash_maker.py`
### config
`ffa`

## `ffa_folding` and `ffa_folding_pulsarx`
### mailcode
`fold` 
### chime_psr_survey_pipeline
`ffa_fold.py`
And, unsurprisingly, it uses several functions from  `sift_farm.py`
### config
`sift_fft:fold_options`
`pulsarx_fold`
`fold`

## finish1 
### mailcode
`finish` 
### chime_psr_survey_pipeline
`finish_up.py`
`sift_farm.py` is what writes the bash script to file, but using code in `finish_bash_maker.py`
`quickclf.py` - this is what runs the PICS AI ranking (run inside apptainer)
### config
`finish`

## finish2
### mailcode
`finish` 
### chime_psr_survey_pipeline
`finish_up_tar_more.py`
`ffa_fold.py` is what writes the bash script to file, but using code in `finish_bash_maker.py`
`check_pipeline_times.py`
### config
`finish`

