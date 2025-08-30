## General Pipeline Info
To run `pipeline.py` you will need to `module load scipy-stack` and `source` an environment which contains `pyyaml`.

The pipeline runs in several stages. `pipeline.py` calls these stages `preprocess`, `dedisp`, `bin2datinf`, `fft`, `ffa`, `ffa_unpack`, `sifting`, `folding`, `folding_pulsarx`, `ffa_folding`, `ffa_folding_pulsarx`, `finish1`, and `finish2`.
(Yes, I know. At least there's no `finish_actualfinish_noreallyImeanitthistime`)

They are each described below, along with the general flow of the pipeline.

First, some general things to note:

To check on the status of the pipeline jobs you can run
```
python pipeline.py -c <path_to_config> --status
```

If you're not quite sure what jobs are going to be set running you can use the `--test` option with `pipeline.py` and it will fake submitting jobs to the scheduler.

The pipeline records the current job numbers corresponding to each part of the pipeline in `jobs.yaml` and records all jobs it submits in `submitted_jobs.yaml`.
This lets the pipeline find partially completed jobs and their slurm log files, and not redo the completed parts if the job needs to be resubmitted. It also allows for a better estimate for the resources used by the pipeline, including those used by failed jobs

For troubleshooting/reproducability the `pipeline.py` output is also recorded to a log `pipeline_run_<date_string>`, and the configuration file being used is recorded as `config_pipeline_run_<date_string>.yaml`.
These aren't produced if you run the pipeline with `--test` or `--status`

Unfortunately `pipeline.py` was a bit of a slowly growing hacky chimera. If writing it anew, I would change the structure significantly. This means it could be far more readable (sorry!) and if you can't parse something feel free to contact me.

## Pipeline Stages and Flow
For this first set of stages (`preprocess`, `dedisp`, `bin2datinf`, `fft`) all the commands to be run are knowable in advance, so they're all set off, with appropriate dependencies, by `pipeline.py`. If you run `python pipeline.py -c <path_to_config>` with no other arguments, it will create the bash scripts for all of these stages and submit them to slurm.

If one fails, you can resubmit the pipeline with `python pipeline.py -c <path_to_config> -r` and it will automatically identify which jobs failed and set the appropriate scripts running again.

This is also the subset of the stages which work with the `-a`/`--auto` option to auto-resubmit jobs if they fail.
This is for when the system is being strange and jobs fail for no apparent reason, but if you resubmit them they run just fine. If you're consistently hitting timeouts and out-of-memory errors, don't use this option. Instead, change the job parameters in the config.
This is not an infinite loop. If a specific part of the pipeline fails an identifying string is written to `failures.csv`, and if that part fails again the script will throw an error and stop resubmitting it.

---
`preprocess` deals with chime data artifacts, makes downsampled filterbank files, and runs RFI mitigation

`dedisp` does the dedispersion. Files are processed in chunks and each chunk written sequentially to a binary file. 

`bin2datinf` unpacks the binary files and reassembles them into `dat` files and writes their accompanying `inf` files. Due to pressure on the cedar file system keeping these as individual files was untenable so they're packed into `dar` files in groups. (`dar` is similar to `tar` but contains an index and is faster at unpacking individual files)
(With a less-dying file system, it's likely more efficient to just keep the dat and inf files)

`fft`  initializes and sets off the META farm which does the `accelsearch`

---

The fft farm itself is not a stage controlled by the pipeline. If it only gets some of the way through you need to set it off again separately (see Debugging)

From here things are a bit messier; stages set each other off, since commands are dependent on the output of the previous stage.
(OK, this isn't technically true for `ffa`, but as `ffa_unpack` and the fft farm operate on the same files they shouldn't be run simultaneously.)

The fft farm runs a `final.sh` script after the farm is complete and this sets off `sifting`, `unpack_ffa`, and `ffa`

---
The next set of stages (`ffa`, `ffa_unpack`, `sifting`, `folding`, or `folding_pulsarx`) are set off outside of `pipeline.py`. But if they timeout or fail, they can be set running again by using `-r` and the `-s`/`--stages` option of the pipeline e.g. 
```
python pipeline.py -c <path_to_config> -r -s folding ffa_unpack ffa
```

So you can't set them off for the first time using `pipeline.py` but you can resubmit them.

Note that `unpack_ffa` and `ffa` are separate; `unpack_ffa` does NOT set off `ffa`. If `unpack_ffa` failed or timed out you always want to resubmit it with `ffa` e.g.
```
python pipeline.py -c <path_to_config> -r -s ffa_unpack ffa
```
---
`sifting` sifts the accelsearch sifting. It is set off by `final.sh` in the fft farm.

`folding` `prepfold`s the sifted `accelsearch` candidates. This is set off by the sifting stage.

`folding_pulsarx` PulsarX folds the sifted `accelsearch` candidates. This is set off by the sifting stage.

`ffa_unpack`. `ffa` does not need to be run on every `dat` file, only a subset. The `final.sh` script in the fft farm does the prep to select which files need to be unpacked from which `dar`s. This stage does the unpacking. It is set off by `final.sh` in the fft farm.
(This used to be run fine but has been timing out as cedar's dying file system slows down.)

`ffa` runs the ffa search (set off by `final.sh` in the fft farm)

---
`finish1` is a later addition to the pipeline and is not fully incorporated into `pipeline.py`. By which I mean 
- It gets automatically set off by `sifting`, and its job number is recorded in `jobs.yaml` and `submitted_jobs.yaml`.
- It will show up in a status check of the pipeline with `python pipeline.py -c <path_to_config> --status`
- It CANNOT be resumed with `pipeline.py -r`.


`finish1` is set off by `sifting` (with dependencies on the other jobs). It  does the following:
- Some cleaning up, like deleting `dat` and `dar` files.
- Runs PICS AI on the prepfold plots to rank candidates and organises them into subdirectories based on those rankings.
- Combines the `single_pulse_search.py` results into a plot.
- `tar`s the ffa candidates and plots, the prepfold plots, and the single pulse plot into one tarball (named `point<pointing>_results_main.tar.gz`) and moves it to `../globus_sync` (so `globus_sync` is on the same level as the pointing directory).

---
There is now some human intervention required. Transfer the results `tar` file, look at the plots, and pick out any potential candidates for follow up observations.

For the ffa candidates, you may want to prepfold/pulsarx_fold them to get more information. The candidate plots will be in the `ffa/products` directory. Create a `followup` directory.
Flip through the ffa plots and move/copy any you'd lilke to fold into the `followup` directory.

E.g. I used this `feh` command
```
feh -rF --on-last-slide hold --action1 "cp %F followup/" *.png
```
to flip through the plots, and copy it into `followup` if you press `1`

`python make_ffa_followup_candfile.py` will now use that to write you a new ffa-style candidates file (default `candidates_followup.csv`) corresponding to just the plots in the `followup` directory.

Transfer `candidates_followup.csv` into the `ffa/products` directory on the cluster.
Then run `python ffa_fold.py`

This sets off the next few (`ffa_folding`, `ffa_folding_pulsarx`, `finish2`) pipeline stages.
Like `finish1`, these aren't really controlled by the pipeline since I didn't get to adding them in, but they will show up in a status check and their job numbers are still recorded in `jobs.yaml` and `submitted_jobs.yaml`. They CANNOT be resumed with `-r` .
(For `ffa_folding` and `ffa_folding_pulsarx` just copying the logic in `pipeline.py` for `folding` and `folding_pulsarx` should work. But I haven't done that or, more importantly, tested it.)

`ffa_folding` `prepfold`s FFA candidates selected for followup.

`ffa_folding_pulsarx` PulsarX folds FFA candidates selected for followup.

`finish2` tars up the new plots and some more things you might want to preserve, e.g. shell scripts, logs, debugging information, raw accelsearch candidates. It will also delete some files that are no longer needed. It also grabs how long the entire pipeline took to run (including failed jobs).

After `finish2` has sucessfully run new tar files will appear in `globus_sync`. 
`point<pointing>_results_extra.tar.gz` contains the folded plots from the ffa files 
(under 	`ffa/products`) as well as the raw results from the acceleration search, and sifted accelsearch candidates.
The latter two are included so that, if you want to, you can fold less significant candidates in the future, or try different sifting algorithms to identify new candidates to fold.

`point<pointing>_batch.tar.gz`
contains all the shell scripts.

`point<pointing>_troubleshoot.tar.gz`
contains other things which might be helpful for troubleshooting: log files and the `rfi_pipeline.py` plots. These include the `pipeline.py` log files and copies of the configuration files used.

`point<pointing>_fdmtyaml.tar.gz` contains all the `.fdmt.yaml` files from the dedispersion phase. This . . . I don't quite remember why this was included but I needed it at some point.

The idea is that these tar files should contain all the information you may want to preserve, after you've deleted everything from the cluster.

E.g. if you observe that pointing again, search it, see a pulsar, and want to know if it was in those earlier observations. You can look at the raw accelsearch results to see if there was anything close in frequency and DM (or any harmonics). If there's nothing there, maybe you notice in the recorded configuration file that you ran `accelsearch` with a higher significance threshold and that's why you missed it. Or you look at the pipeline logs and notice the githash for `pulsar_code_bits_and_pieces` is from before you made some improvements to the RFI pipeline. Or maybe there's no reason you wouldn't have seen it earlier and it's an intermittent pulsar or something.
